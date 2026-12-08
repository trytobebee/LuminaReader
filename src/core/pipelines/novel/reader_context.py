"""Bounded, extractive context shared by raw-reading and compact-index loops.

Signals rank verbatim passages, never assert a person's fate or resolve quotes,
negation, historical time, identity, or numeric conflicts on their own.
"""
from collections import Counter
import json
import math
import re
import heapq

from .qa import terms


def encoded(value):return json.dumps(value,ensure_ascii=False,separators=(',',':'))


def passage_order(ref):
    parts=re.fullmatch(r'c(\d+)p(\d+)',ref)
    return tuple(map(int,parts.groups())) if parts else (0,0)


def memory(evidence,query,max_chars=12000,priority_refs=(),*,claim_refs=(),focus_refs=()):
    """Keep bounded raw evidence, with soft boot hints and diverse state changes."""
    selected={};size=0;per_chapter=Counter()
    def add(ref):
        nonlocal size
        if ref not in evidence or ref in selected:return
        p=evidence[ref]
        if size+len(p['text'])>max_chars:return
        selected[ref]={'chapter_index':p['chapter_index'],'text':p['text']}
        size+=len(p['text']);per_chapter[p['chapter_index']]+=1
    for ref in dict.fromkeys(claim_refs):add(ref)
    focus_start=size
    for ref in dict.fromkeys(focus_refs):
        if ref in evidence and size-focus_start+len(evidence[ref]['text'])<=max_chars//3:add(ref)
    # Bootstrap matches are navigation hints, not a permanent claim pin list.
    soft_start=size
    for ref in dict.fromkeys(priority_refs):
        if ref in evidence and size-soft_start+len(evidence[ref]['text'])<=max_chars//12:add(ref)
    words=terms(query);tokens={ref:terms(p['text']) for ref,p in evidence.items()}
    frequency=Counter(word for row in tokens.values() for word in row)
    groups={}
    for ref,p in evidence.items():
        text=p['text']
        # These are source-selection cues, not semantic extraction rules.
        negative=bool(re.search(r'没有死|没死|未死|幸存|获救|救下|生死[不未]|活了下来',text))
        terminal=bool(re.search(r'死了|死亡|自尽|击杀|斩杀|杀死|杀掉|吞噬|吞食|消散|化[为作].{0,5}(虚无|灰)|道基毁|突破失败',text))
        identity=bool(re.search(r'本身就是|本来就是|原来是|身份|境界.{0,8}(下降|跌|突破)|(下降|跌).{0,8}境界',text))
        numeric=bool(re.search(r'[一二三四五六七八九十\d]+品.{0,6}(初期|中期|后期|境界)|三位|第三位|又一位',text))
        relevance=sum(math.log(1+len(evidence)/(1+frequency[w])) for w in words&tokens[ref])
        score=max(negative*32,terminal*28,identity*24,numeric*8)+relevance
        if ref not in selected:groups.setdefault(p['chapter_index'],[]).append((score,ref))
    # Re-rank cheaply for chapter diversity, while permitting multiple decisive
    # paragraphs from one scene. No chapter or character names are special.
    heap=[]
    def push(chapter,offset):
        group=groups[chapter]
        if offset<len(group):
            score,ref=group[offset]
            heapq.heappush(heap,(-score/(1+.04*per_chapter[chapter]),passage_order(ref),ref,chapter,offset))
    for chapter,group in groups.items():
        group.sort(key=lambda r:(-r[0],passage_order(r[1])));push(chapter,0)
    while heap and size<max_chars:
        _,_,ref,chapter,offset=heapq.heappop(heap);add(ref);push(chapter,offset+1)
    return selected


def requested_refs(state):
    refs=list(state.get('gap_focus_refs',[]))
    for step in reversed(state.get('recipe_steps',[])):
        if step.get('tool') not in {'get_evidence','extract'} or step['id'].startswith('boot_'):continue
        args=step.get('arguments',{})
        for field in ('refs','passage_ids'):
            values=args.get(field,[])
            if isinstance(values,list):refs.extend(r for r in values if isinstance(r,str) and r in state['evidence'])
    return list(dict.fromkeys(refs))


def catalog_projection(value,max_chars=3600):
    """Project even an old oversized cached page with an honest continuation."""
    rows=value.get('chapters',[])
    offset=value.get('offset')
    if offset is None:offset=(value.get('next_offset') or value.get('total',len(rows)))-len(rows)
    preview=[]
    for row in rows:
        candidate=preview+[row]
        if preview and len(encoded(candidate))>max_chars:break
        preview=candidate
    result={k:v for k,v in value.items() if k not in {'chapters','chapter_ids','next_call'}}
    end=offset+len(preview)
    result.update(chapters=preview,chapter_ids=[r['chapter_index'] for r in preview],offset=offset,
        next_offset=end if end<value.get('total',end) else None)
    if result['next_offset'] is not None:
        args={**value.get('range',{}),'offset':end,'limit':value.get('requested_limit',24)}
        result['next_call']={'tool':'catalog','arguments':args}
    return result


def evidence_coverage(state):
    return {'retrieved_chapters':sorted({p['chapter_index'] for p in state['evidence'].values()}),
        'stored_passages':len(state['evidence']),'fully_read_chapters':state.get('fully_read',[]),
        'note':'已读取但未展示的正文仍在证据库；未取回或未展示均不代表原书缺失。'}


def bounded_observations(values,project,limit):
    items=[(key,project(value)) for key,value in values.items()]
    chosen={};seen=set();size=0
    # Reserve one real directory page before other observations consume the
    # whole window. The page carries its exact continuation and range.
    latest=next(((k,v) for k,v in reversed(items) if 'chapters' in v and 'total' in v),None)
    for key,value in ([latest] if latest else [])+list(reversed(items)):
        signature=encoded(value)
        if signature in seen or size+len(encoded({key:value}))>limit:continue
        chosen[key]=value;seen.add(signature);size+=len(encoded({key:value}))
    return {key:chosen[key] for key,_ in items if key in chosen}


def source_observation(value):
    if 'passages' in value:
        return {'passage_id_preview':value.get('passage_ids',[])[:60],
            'returned_passages':len(value.get('passage_ids',[])),'next_cursor':value.get('next_cursor'),
            'fully_read':value.get('fully_read',[]),'total_passages':value.get('total_passages'),
            'note':'正文已进入证据库；完整passage_ids仍可用$调用ID.passage_ids引用，不受预览长度限制。'}
    if 'chapters' in value and 'total' in value:return catalog_projection(value)
    return {k:v for k,v in value.items() if not k.startswith('_')}
