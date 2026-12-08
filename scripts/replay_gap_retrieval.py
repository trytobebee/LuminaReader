"""Free local source acquisition from frozen traces, not regenerated answers."""
from contextlib import ExitStack,closing
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.core.pipelines.novel.compact_harness import CompactHarness,VERSION
from src.core.pipelines.novel.reader_harness import Limits,write_json
from scripts.replay_harness_context import OLD,fingerprints

OUT=ROOT/'data/offline-gap-retrieval/2026-12-08'


def replay(case,arm,output,clear_required=False):
    checkpoint=json.loads((OLD/arm/'jobs'/case['id']/'checkpoint.json').read_text())
    if clear_required:checkpoint['state']['required_chapter_ids']=[]
    with tempfile.TemporaryDirectory() as tmp,closing(sqlite3.connect('file:'+str(OLD/arm/'book.db')+'?mode=ro',uri=True)) as conn:
        conn.row_factory=sqlite3.Row;target=Path(tmp);path=target/'checkpoint.json';write_json(path,checkpoint)
        h=CompactHarness(conn,'unused',target,checkpoint['revision'],case['question'],scope=case['scope'],
            limits=Limits(),checkpoint=path)
        old_evidence=deepcopy(h.state['evidence']);old_steps=len(h.state['steps']);old_calls=h.meter.summary()['api_requests']
        decision=None if clear_required else deepcopy(checkpoint['state'].get('pending_final'))
        progress=h.fill_evidence_gaps(decision,final=True)
        packet=h.final_packet()
        assert len(json.dumps(packet,ensure_ascii=False))<h.limits.max_input_chars
        assert h.meter.summary()['api_requests']==old_calls and h.meter.summary(include_carried=False)['api_requests']==0
        assert len(h.state['steps'])<=h.limits.max_steps
        assert progress['local_steps']<=h.limits.max_gap_steps and progress['new_source_chars']<=h.limits.max_gap_source_chars
        assert all(h.state['evidence'][r]==v for r,v in old_evidence.items())
        for ref in progress['added_passages']:
            row=h.state['evidence'][ref]
            assert dict(h.tools.paragraphs(row['chapter_index']))[ref]==row['text']
        proof={ref:{'previously_read':ref in old_evidence,'now_read':ref in h.state['evidence'],
            'final_visible':ref in packet['original_evidence']} for ref in case[arm]['audit'].get('key_proof_memory',{})}
        result={'new_model_calls':0,'new_cost_usd':0,'added_passages':len(progress['added_passages']),
            'old_source_chars':checkpoint['state']['source_chars'],'new_source_chars':h.state['source_chars'],
            'old_steps':old_steps,'new_steps':len(h.state['steps']),
            'retrieval':progress,'proof':proof,'attempts':h.state['gap_retrieval']['attempts']}
        write_json(output/'packet.json',packet);write_json(output/'checkpoint.json',json.loads(path.read_text()))
        write_json(output/'result.json',result)
        return result


def main():
    before=fingerprints();old=json.loads((OLD/'report.json').read_text());cases=[]
    with ExitStack() as stack:
        guards=[stack.enter_context(patch(name,side_effect=AssertionError('Offline: network and model calls forbidden'))) for name in
            ['src.core.pipelines.novel.reader_harness.completion','src.core.pipelines.novel.batch.completion',
             'src.core.pipelines.novel.model_client.openai_completion','src.core.pipelines.novel.compact_harness.count_openai_input',
             'socket.create_connection','socket.socket.connect']]
        for case in old['cases']:
            row={'id':case['id'],'label':case['label']}
            for arm in ('legacy','compact'):row[arm]=replay(case,arm,OUT/arm/case['id'])
            cases.append(row)
        full=next(r for r in old['cases'] if r['id']=='full_census')
        cursor_only=replay(full,'legacy',OUT/'pagination-only',clear_required=True)
        for arm in ('legacy','compact'):
            measured=next(r for r in cases if r['id']=='full_census')[arm]['proof']
            assert all(r['now_read'] and r['final_visible'] for r in measured.values())
        # These targets are validation-only references from the existing audit;
        # the controller never receives this list.
        assert all(cursor_only['proof'][ref]['now_read'] and cursor_only['proof'][ref]['final_visible']
            for ref in full['legacy']['audit']['key_proof_memory'] if not full['legacy']['audit']['key_proof_memory'][ref]['stored'])
        assert not any(g.call_count for g in guards)
    assert before==fingerprints()
    report={'status':'offline_verified','harness':VERSION,'model_calls':0,'network_calls':0,'new_cost_usd':0,
        'historical_files_checked':len(before),'historical_files_changed':0,'new_answers_generated':0,
        'interpretation':'Local retrieval and source visibility verified; semantic conclusions and answer scores are not regenerated.',
        'code_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT/'src/core/pipelines/novel').glob('*.py'))},
        'cases':cases,'pagination_only':cursor_only}
    write_json(OUT/'report.json',report)
    for row in cases:
        if row['id']=='full_census':
            for arm in ('legacy','compact'):
                p=row[arm];print(json.dumps({'case':row['id'],'arm':arm,'added_passages':p['added_passages'],
                    'added_chars':p['new_source_chars']-p['old_source_chars'],'local_steps':p['retrieval']['local_steps'],
                    'unread_before':sum(not r['previously_read'] for r in p['proof'].values()),
                    'read_now':sum(r['now_read'] for r in p['proof'].values()),
                    'visible_now':sum(r['final_visible'] for r in p['proof'].values())},ensure_ascii=False))
    print(json.dumps({'model_calls':0,'new_cost_usd':0,'immutable_files_checked':len(before)}))


if __name__=='__main__':main()
