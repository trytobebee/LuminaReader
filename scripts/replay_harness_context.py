"""Offline context replay: immutable old states, no new model answers or scores."""
from contextlib import ExitStack,closing
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.core.pipelines.novel.compact_harness import CompactHarness,CompactTools,VERSION
from src.core.pipelines.novel.compact_index import index_path
from src.core.pipelines.novel.reader_context import memory,requested_refs
from src.core.pipelines.novel.reader_harness import Limits,write_json
from src.core.pipelines.novel.reader_workflows import canonical
from src.core.pipelines.novel.usage import UsageMeter

OLD=ROOT/'data/index-ablation/2026-12-07'
OUT=ROOT/'data/offline-harness-replay/2026-12-08'


def fingerprints():return {str(p.relative_to(OLD)):hashlib.sha256(p.read_bytes()).hexdigest() for p in OLD.rglob('*') if p.is_file()}


def hydrate(conn,case,arm,checkpoint):
    # Do not run constructor bootstrap, saved pending actions, or the model.
    h=CompactHarness.__new__(CompactHarness)
    h.question=case['question'];h.context={'scope':case['scope'],'history':[],'current_chapter':None}
    h.limits=Limits();h.state=deepcopy(checkpoint['state'])
    h.meter=UsageMeter();h.meter.carry(checkpoint['usage'])
    h.settled_cost=checkpoint['settled_cost'];h.reservations=checkpoint['reservations']
    h.tools=CompactTools(conn,None,index_path(OLD/arm/'book.db'));h.tools.question_scope=case['scope']
    # Re-evaluate catalog calls only, from the same index and saved arguments.
    # No new read/scan/get_evidence action is executed or added to old evidence.
    for step in h.state['recipe_steps']:
        if step.get('tool')=='catalog':
            args=h.resolve(step['arguments'])
            h.state['observations'][step['id']]=h.tools.tool_catalog(args,h.state)
    return h


def main():
    before=fingerprints();report=json.loads((OLD/'report.json').read_text());result=[]
    guards=['src.core.pipelines.novel.reader_harness.completion',
        'src.core.pipelines.novel.batch.completion','src.core.pipelines.novel.model_client.openai_completion',
        'src.core.pipelines.novel.compact_harness.count_openai_input','socket.create_connection','socket.socket.connect']
    with ExitStack() as stack:
        mocks=[stack.enter_context(patch(name,side_effect=AssertionError('Offline replay forbids network/model calls'))) for name in guards]
        for case in report['cases']:
            row={'id':case['id'],'label':case['label']}
            for arm in ('legacy','compact'):
                job=OLD/arm/'jobs'/case['id'];ck=json.loads((job/'checkpoint.json').read_text())
                receipts=[json.loads(p.read_text()) for p in sorted((job/'requests').glob('*.json'))]
                old_payload=json.loads(receipts[-1]['messages'][-1]['content'])
                old_visible=old_payload.get('original_evidence',old_payload.get('state',{}).get('evidence_memory',{}))
                with closing(sqlite3.connect('file:'+str(OLD/arm/'book.db')+'?mode=ro',uri=True)) as conn:
                    conn.row_factory=sqlite3.Row;h=hydrate(conn,case,arm,ck)
                    view=h.view();packet=h.final_packet(view);new_visible=packet['original_evidence']
                    assert view['evidence_memory']==new_visible
                    assert len(canonical(packet))<h.limits.max_input_chars
                    assert all(ref in ck['state']['evidence'] and p['text']==ck['state']['evidence'][ref]['text'] for ref,p in new_visible.items())
                    same_size=memory(h.state['evidence'],h.question,7000,h.state.get('priority_refs',[]),
                        claim_refs=h.state.get('claim_refs',[]),focus_refs=requested_refs(h.state))
                    refs=list(case[arm]['audit'].get('key_proof_memory',{}))
                    if case['id']=='rank':refs=['c1753p1','c1821p18','c1834p34']
                    proof={ref:{'stored':ref in ck['state']['evidence'],'old_visible':ref in old_visible,
                        'new_at_old_7000_char_budget':ref in same_size,'new_final_visible':ref in new_visible} for ref in refs}
                    pages=[]
                    first=next((s for s in h.state['recipe_steps'] if s.get('tool')=='catalog'),None)
                    if first:
                        args=h.resolve(first['arguments']);seen=[];offset=args.get('offset',0)
                        expected=[r['chapter_index'] for r in h.tools.scoped(args)][offset:]
                        while True:
                            page=h.tools.tool_catalog({**args,'offset':offset},h.state)
                            assert len(canonical(page))<5000
                            pages.append({'offset':offset,'count':len(page['chapter_ids']),'next_offset':page['next_offset']})
                            seen.extend(page['chapter_ids'])
                            if page['next_offset'] is None:break
                            assert page['next_offset']>offset;offset=page['next_offset']
                        assert seen==expected and len(seen)==len(set(seen))
                    value={'probe_refs':proof,'old_visible_passages':len(old_visible),'new_visible_passages':len(new_visible),
                        'old_final_payload_chars':len(canonical(old_payload)),'new_final_payload_chars':len(canonical(packet)),
                        'new_original_text_chars':sum(len(p['text']) for p in new_visible.values()),
                        'catalog_pages':pages,'catalog_visible_in_view':{key:len(v['chapters']) for key,v in view['observations'].items() if 'chapters' in v},
                        'stored_evidence_unchanged':h.state['evidence']==ck['state']['evidence']}
                    row[arm]=value;write_json(OUT/arm/(case['id']+'.packet.json'),packet)
            result.append(row)
        assert not any(m.call_count for m in mocks)
    after=fingerprints();assert before==after
    output={'status':'offline_verified','harness':VERSION,'source_commit':'53bbc21',
        'model_calls':0,'network_calls':0,'new_cost_usd':0,'new_answers_generated':0,
        'source_files_checked':len(before),'source_files_changed':0,
        'interpretation':'Evidence visibility and page coverage only; no new answer or accuracy score is inferred.',
        'new_code_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT/'src/core/pipelines/novel').glob('*.py'))},
        'cases':result}
    write_json(OUT/'report.json',output)
    for r in result:
        for arm in ('legacy','compact'):
            probes=list(r[arm]['probe_refs'].values())
            if probes:print(json.dumps({'case':r['id'],'arm':arm,'stored':sum(x['stored'] for x in probes),
                'old_visible':sum(x['old_visible'] for x in probes),'new_visible':sum(x['new_final_visible'] for x in probes),
                'same_7000_budget':sum(x['new_at_old_7000_char_budget'] for x in probes)},ensure_ascii=False))
    print(json.dumps({'model_calls':0,'new_cost_usd':0,'immutable_files_checked':len(before)}))


if __name__=='__main__':main()
