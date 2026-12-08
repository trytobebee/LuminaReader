"""Deterministic, bounded source acquisition. Never decides book facts.

Targets come from required chapters, explicit retrieval requests and actual
unfinished tool cursors. No novel names, chapter numbers or answer keys.
"""
import hashlib
import json
import re

from .reader_tools import ToolError
from .usage import UsageLimitError


def key(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]


def attempt_key(tool,args):
    normalized={k:v for k,v in args.items() if k not in {'max_chars','_scope'}}
    if tool in {'read','scan'}:normalized.setdefault('cursor',0)
    for field in ('chapter_ids','terms'):
        if isinstance(normalized.get(field),list):normalized[field]=sorted(set(normalized[field]))
    return key([tool,normalized])


def scope(h):
    selected=h.tools.scoped(h.context.get('scope') or {})
    return {r['chapter_index'] for r in selected}


def missing(h):
    acquired={p['chapter_index'] for p in h.state['evidence'].values()}
    allowed=scope(h)
    return sorted(set(h.state['required_chapter_ids'])&allowed-acquired)


def register(h,decision):
    trace=h.state.setdefault('gap_retrieval',{'steps':0,'source_chars':0,'attempts':[],'requests':[],'errors':[]})
    requests=(decision or {}).get('retrieval_gaps',[])
    if not isinstance(requests,list):trace['errors'].append('invalid_retrieval_gap_list');requests=[]
    requests=list(requests)
    # Older decisions only declared prose gaps. Turn explicit acquisition
    # deficiencies into bounded lookup requests, without interpreting facts.
    if not requests:
        unresolved=(decision or {}).get('unresolved',[])
        for text in (unresolved if isinstance(unresolved,list) else [])[:3]:
            if not isinstance(text,str) or not re.search(r'未读|未取回|缺少.*原文|缺失|尚缺|未核对|资料不足|材料不足|节录不足',text):continue
            if re.search(r'未读.{0,20}(之前|之后)|范围之外|未纳入',text):continue
            names=sorted((n for n in h.tools.names if 2<=len(n)<=20 and n in text),key=lambda n:(-len(n),n))[:3]
            if names:requests.append({'query':' '.join(names+[text[:200]])[:300],'origin':'legacy_unresolved'})
    for row in requests[:12]:
        if not isinstance(row,dict):continue
        refs=row.get('refs',[]);ids=row.get('chapter_ids',[]);query=row.get('query','')
        if (not isinstance(refs,list) or len(refs)>80 or any(not isinstance(r,str) or not re.fullmatch(r'c\d+p\d+',r) for r in refs)
            or not isinstance(ids,list) or len(ids)>20 or any(type(n) is not int for n in ids)
            or not isinstance(query,str) or len(query)>300):
            trace['errors'].append('invalid_retrieval_gap');continue
        if not refs and not ids and not query.strip():continue
        request={'refs':refs,'chapter_ids':ids,'query':query.strip()}
        identity=key(request)
        if not any(r['key']==identity for r in trace['requests']) and len(trace['requests'])<12:
            trace['requests'].append({**request,'key':identity,'origin':row.get('origin','model_explicit')})
    return trace


def cursor_tasks(h):
    """Only advance the same request's cursor; range changes are not a resume."""
    latest={}
    for step in h.state['recipe_steps']:
        if step.get('tool') not in {'read','scan'}:continue
        try:args=h.resolve(step['arguments'])
        except ToolError:continue
        normalized={k:v for k,v in args.items() if k not in {'cursor','max_chars','_scope'}}
        if isinstance(normalized.get('terms'),list):normalized['terms']=sorted(set(normalized['terms']))
        if isinstance(normalized.get('chapter_ids'),list):normalized['chapter_ids']=sorted(set(normalized['chapter_ids']))
        identity=key([step['tool'],normalized])
        observation=h.state['observations'].get(step['id'],{})
        latest.pop(identity,None)
        latest[identity]=(step,args,observation)
    tasks=[]
    allowed=scope(h)
    for step,args,observation in reversed(list(latest.values())):
        cursor=observation.get('next_cursor')
        if type(cursor) is not int:continue
        if step['tool']=='read':inside=set(args.get('chapter_ids',[]))<=allowed
        else:inside={r['chapter_index'] for r in h.tools.scoped(args)}<=allowed
        if inside:tasks.append({'tool':step['tool'],'arguments':{**args,'cursor':cursor},
            'reason':'unfinished_page','parent':step['id'],'auto':step['id'].startswith('gap_auto_')})
    return tasks


def plan(h,trace):
    allowed=scope(h);pages=cursor_tasks(h)
    tasks=[t for t in pages if t['auto']];soft=[]
    unread=missing(h)
    if unread:tasks.append({'tool':'read','arguments':{'chapter_ids':unread[:8]},'reason':'required_source_missing'})
    for request in trace['requests']:
        destination=soft if request.get('origin')=='legacy_unresolved' else tasks
        ids=set(request['chapter_ids'])|{int(re.match(r'c(\d+)',r)[1]) for r in request['refs'] if r not in h.state['evidence']}
        ids.update(request.get('candidates',[]))
        needed=sorted((ids&allowed)-set(h.state['fully_read']))
        if needed:destination.append({'tool':'read','arguments':{'chapter_ids':needed[:8]},'reason':'explicit_retrieval_gap','request':request['key']})
        elif request['query'] and 'candidates' not in request:
            destination.append({'tool':'search','arguments':{**(h.context.get('scope') or {}),'query':request['query'],
                'mode':'index','limit':6},'reason':'gap_index_lookup','request':request['key']})
        elif request['query'] and request.get('candidates')==[] and not request.get('original_lookup'):
            destination.append({'tool':'search','arguments':{**(h.context.get('scope') or {}),'query':request['query'],
                'mode':'original','limit':6},'reason':'gap_original_lookup','request':request['key']})
    tasks.extend(t for t in pages if not t['auto'])
    tasks.extend(soft)
    return tasks


def summary(h):
    trace=h.state.get('gap_retrieval',{})
    pending=[];allowed=scope(h)
    for request in trace.get('requests',[]):
        refs=[r for r in request['refs'] if r not in h.state['evidence']]
        ids=sorted((set(request['chapter_ids'])|set(request.get('candidates',[]))|{int(re.match(r'c(\d+)',r)[1]) for r in refs})-set(h.state['fully_read']))
        if refs or ids or (request['query'] and not request.get('candidates')):
            pending.append({'id':request['key'],'missing_refs':refs,'chapter_ids':ids,
                'outside_scope':sorted(set(ids)-allowed),'query':request['query'],'origin':request.get('origin','model_explicit')})
    return {'local_steps':trace.get('steps',0),'new_source_chars':trace.get('source_chars',0),
        'unread_required_chapters':missing(h),'unfinished_pages':len(cursor_tasks(h)),
        'pending_requests':pending,
        'stop_reason':trace.get('stop_reason'),'errors':trace.get('errors',[]),
        'note':'补检只提供原文，不自动确认死亡、境界、身份或完整计数。'}


def acquire(h,decision=None,final=False):
    trace=register(h,decision);start=set(h.state['evidence'])
    allowance=h.limits.max_gap_steps if final else min(2,h.limits.max_gap_steps)
    done=0
    while done<allowance:
        tasks=plan(h,trace)
        attempted={r['key'] for r in trace['attempts']}
        task=next((t for t in tasks if attempt_key(t['tool'],t['arguments']) not in attempted),None)
        if task is None:break
        if trace['steps']>=h.limits.max_gap_steps or len(h.state['steps'])>=h.limits.max_steps:
            trace['stop_reason']='local_step_limit';break
        available=min(h.limits.max_gap_page_chars,h.limits.max_gap_source_chars-trace['source_chars'],
            h.limits.max_source_chars-h.state['source_chars'])
        if available<100:trace['stop_reason']='source_char_limit';break
        trace.pop('stop_reason',None)
        args=dict(task['arguments'])
        if task['tool'] in {'read','scan'}:args['max_chars']=available
        identity=attempt_key(task['tool'],args)
        call_id='gap_auto_'+str(trace['steps'])
        while call_id in h.state['observations']:call_id+='x'
        record={'key':identity,'id':call_id,'reason':task['reason'],'tool':task['tool'],'arguments':args}
        trace['attempts'].append(record);trace['steps']+=1;done+=1
        previous=h.state['source_chars']
        # A crash after execute/save must not resume by publishing a decision
        # made before this source-acquisition attempt.
        if h.state.get('pending_final') is not None:h.state['gap_recheck_required']=True
        try:
            h.execute({'id':call_id,'tool':task['tool'],'arguments':args})
            result=h.state['observations'][call_id]
            if task.get('request') and task['tool']=='search':
                request=next(r for r in trace['requests'] if r['key']==task['request'])
                request['candidates']=result.get('chapter_ids',[])
                if args['mode']=='original':request['original_lookup']=True
            record.update(added_passages=[r for r in result.get('passage_ids',[]) if r not in start],
                next_cursor=result.get('next_cursor'))
            if type(result.get('next_cursor')) is int and result['next_cursor']<=args.get('cursor',0):
                trace['errors'].append('non_advancing_cursor');trace['stop_reason']='non_advancing_cursor';break
        except (ToolError,UsageLimitError,KeyError,ValueError) as error:
            record['error']=str(error);trace['errors'].append(str(error));trace['stop_reason']='tool_error';break
        finally:
            trace['source_chars']+=h.state['source_chars']-previous
            h.save()
    added=sorted(set(h.state['evidence'])-start)
    if plan(h,trace) and trace['steps']>=h.limits.max_gap_steps:
        trace['stop_reason']='local_step_limit'
    elif not plan(h,trace):
        if summary(h)['pending_requests']:trace['stop_reason']='unresolved_lookup'
        else:trace.pop('stop_reason',None)
    if not added:h.state['gap_recheck_required']=False
    # Pin newly acquired proof in the shared raw-memory channel, not a fact ledger.
    from .reader_context import memory
    focused=memory({r:h.state['evidence'][r] for r in added},h.question,2500)
    h.state['gap_focus_refs']=list(dict.fromkeys(h.state.get('gap_focus_refs',[])+list(focused)))
    h.save()
    return {'added_passages':added,**summary(h)}
