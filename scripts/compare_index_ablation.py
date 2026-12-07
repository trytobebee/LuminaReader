"""One frozen two-arm run. Preparation is offline; --run explicitly spends.

Terminal slots (including failures) are never regenerated. A slot interrupted
with unknown spend needs manual accounting, rather than an automatic retry.
"""
import argparse
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.core.pipelines.novel.index_ablation import backup,legacy_index
from src.core.pipelines.novel.compact_index import index_path
from src.core.pipelines.novel.compact_harness import CompactHarness,PROMPT,VERSION
from src.core.pipelines.novel.compact_runtime import revision
from src.core.pipelines.novel.model_client import model_identity
from src.core.pipelines.novel.reader_harness import Limits,write_json

EXPERIMENT=ROOT/'data/index-ablation/2026-12-07'
PILOT=ROOT/'data/version-comparison/v2'
LIMITS=Limits()


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def code_hashes():
    files=sorted((ROOT/'src/core/pipelines/novel').glob('*.py'))+[Path(__file__)]
    return {str(p.relative_to(ROOT)):sha(p) for p in files}


def save(report):
    report['updated_at']=datetime.now(timezone.utc).isoformat()
    write_json(EXPERIMENT/'report.json',report)


def prepare():
    contract_path=EXPERIMENT/'contract.json'
    if contract_path.exists():return json.loads(contract_path.read_text())
    if model_identity()!=['openai','gpt-6.1-sol','medium']:raise ValueError('Expected frozen GPT-6.1 Sol / medium configuration')
    historical=json.loads((PILOT/'comparison.json').read_text())
    arms={}
    for arm in ('legacy','compact'):
        database=EXPERIMENT/arm/'book.db';backup(PILOT/'book.db',database)
        if arm=='legacy':legacy_index(database)
        else:backup(PILOT/'compact-index.sqlite3',index_path(database))
        with closing(sqlite3.connect(index_path(database))) as conn:
            manifest=json.loads(conn.execute("SELECT value FROM meta WHERE key='manifest'").fetchone()[0])
            counts=dict(conn.execute('SELECT kind,count(*) FROM records GROUP BY kind'))
        arms[arm]={'database':str(database),'database_sha256':sha(database),'index_sha256':sha(index_path(database)),
            'source_revision':manifest['source_revision'],'revision':revision(database),'capabilities':counts}
    if arms['legacy']['source_revision']!=arms['compact']['source_revision']:raise ValueError('Raw sources differ')
    cases=[{'id':row['id'],'label':row['label'],'question':row['question'],'scope':row['scope'],'history':[],
        'review':{'items':[{'criterion':item['criterion']} for item in row['review']['items']],
                  'sources':row['review']['sources']},
        'order':['legacy','compact'] if i%2==0 else ['compact','legacy']}
        for i,row in enumerate(historical['cases'])]
    if len(cases)!=5:raise ValueError('Expected the five existing questions')
    contract={'experiment':'index-ablation-2026-12-07','harness':VERSION,'code_sha256':code_hashes(),
        'prompt_sha256':hashlib.sha256(PROMPT.encode()).hexdigest(),'model':model_identity(),
        'limits':asdict(LIMITS),'max_total_usd':5,'historical_report_sha256':sha(PILOT/'comparison.json'),
        'pricing':{'source':'https://developers.openai.com/api/docs/models/gpt-6.1-sol','checked':'2026-12-07',
            'standard_per_million':{'input':2,'cached':.1,'cache_write':2.5,'output':10}},
        'protocol':['Only supplied index content differs; same raw book, question, prompt, tools, loop, model and caps.',
            'No answer cache, tool cache or learned workflow is shared across arms or questions.',
            'Neither reference answers nor review rubric is supplied to either model.',
            'Missing rich indexes remain absent; chapter hints localized lexically at runtime without new facts.',
            'Alternating order AB/BA. One sample per arm/question; no repair reruns. Failures are outcomes.',
            'New semantic preprocessing calls/cost: 0. Historical V1 preprocessing cost is unknown.',
            'Actual cached-token cost and normalized uncached-input cost are both reported.'],
        'arms':arms,'cases':cases}
    EXPERIMENT.mkdir(parents=True,exist_ok=True)
    write_json(contract_path,contract)
    save({'experiment':contract['experiment'],'status':'prepared','contract':contract,'cases':[
        {**{k:r[k] for k in ('id','label','question','scope','order','review')},'legacy':None,'compact':None} for r in cases]})
    return contract


def verify(contract):
    if code_hashes()!=contract['code_sha256']:raise RuntimeError('Harness/runner code changed after freeze; stop, do not silently re-run')
    if model_identity()!=contract['model'] or asdict(LIMITS)!=contract['limits']:raise RuntimeError('Model or limits changed')
    for arm in contract['arms'].values():
        database=Path(arm['database'])
        if sha(database)!=arm['database_sha256'] or sha(index_path(database))!=arm['index_sha256']:raise RuntimeError('Frozen book/index changed')


def run():
    contract=prepare();verify(contract)
    report=json.loads((EXPERIMENT/'report.json').read_text())
    for row in report['cases']:
        for arm in row['order']:
            if row[arm] is not None:
                if row[arm].get('status')=='running':raise RuntimeError('Interrupted slot: inspect saved usage/reservations before any further paid work')
                continue
            verify(contract)
            # All physical requests, including retries, share each slot's cap.
            held=sum((r.get(a) or {}).get('cost_and_reservations_usd',0) for r in report['cases'] for a in ('legacy','compact'))
            if held+LIMITS.max_cost_usd>contract['max_total_usd']+1e-8:raise RuntimeError('Experiment budget unavailable')
            job=EXPERIMENT/arm/'jobs'/row['id'];job.mkdir(parents=True,exist_ok=True)
            row[arm]={'status':'running','cost_and_reservations_usd':LIMITS.max_cost_usd}
            report.update(status='running',active={'case':row['id'],'arm':arm});save(report)
            harness=None;start=time.perf_counter()
            try:
                with closing(sqlite3.connect(contract['arms'][arm]['database'])) as conn:
                    conn.row_factory=sqlite3.Row
                    harness=CompactHarness(conn,'',job,contract['arms'][arm]['revision'],row['question'],
                        history=[],scope=row['scope'],limits=LIMITS,checkpoint=job/'checkpoint.json')
                    def capture():
                        usage=harness.meter.summary()
                        row[arm].update(usage=usage,cost_and_reservations_usd=round(harness.settled_cost+sum(harness.reservations),6))
                        save(report)
                    harness.meter.on_change=capture
                    result=harness.run()
                    result.update(status='completed',elapsed_s=round(time.perf_counter()-start,3),
                        cost_and_reservations_usd=round(harness.settled_cost+sum(harness.reservations),6),
                        source={'paragraphs':len(harness.state['evidence']),'chars':harness.state['source_chars'],
                            'chapters':len({p['chapter_index'] for p in harness.state['evidence'].values()}),
                            'fully_read':harness.state['fully_read']},
                        normalized_uncached_usd=round((harness.meter.summary()['input_tokens']*2+harness.meter.summary()['output_tokens']*10)/1e6,6))
                    row[arm]=result;write_json(job/'result.json',result);save(report)
            except Exception as error:
                row[arm].update(status='failed',error=f'{type(error).__name__}: {error}',elapsed_s=round(time.perf_counter()-start,3))
                if harness:
                    row[arm].update(usage=harness.meter.summary(),cost_and_reservations_usd=round(harness.settled_cost+sum(harness.reservations),6))
                    harness.save()
                report.update(status='needs_attention');save(report)
                raise
            finally:
                if harness:harness.meter.on_change=None
            print(json.dumps({'case':row['id'],'arm':arm,'outcome':row[arm]['harness']['outcome'],
                'usage':row[arm]['usage'],'elapsed_s':row[arm]['elapsed_s']},ensure_ascii=False),flush=True)
    report.update(status='awaiting_source_review',active=None);save(report)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--run',action='store_true');args=parser.parse_args()
    if args.run:run()
    else:
        c=prepare();verify(c)
        print(json.dumps({'status':'prepared_no_model_calls','cases':len(c['cases']),
            'arms':{k:v['capabilities'] for k,v in c['arms'].items()},'max_total_usd':c['max_total_usd']},ensure_ascii=False))
