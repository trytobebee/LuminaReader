"""Offline execution audit. Reads saved state; never calls an API."""
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.core.pipelines.novel.reader_harness import write_json

EXPERIMENT=ROOT/'data/index-ablation/2026-12-07'
# Shared source checks, not instructions or facts supplied to the model.
CENSUS_REFS=['c1777p23','c1777p25','c1777p30','c1777p46','c1778p7',
    'c1791p11','c1792p64','c1820p42','c1835p54','c1836p29','c1752p37']


def audit():
    report=json.loads((EXPERIMENT/'report.json').read_text());cases=[]
    for row in report['cases']:
        case={'id':row['id']}
        for arm in ('legacy','compact'):
            job=EXPERIMENT/arm/'jobs'/row['id'];checkpoint=job/'checkpoint.json'
            if not checkpoint.exists():continue
            ck=json.loads(checkpoint.read_text());state=ck['state'];requests=[]
            receipts=[json.loads(f.read_text()) for f in sorted((job/'requests').glob('*.json'))]
            for i,r in enumerate(receipts):
                payload=json.loads(r['messages'][-1]['content'])
                after=r.get('after_usage') or (receipts[i+1]['before_usage'] if i+1<len(receipts) else ck['usage'])
                requests.append({'action':r.get('decision',{}).get('action'),
                    'usage_delta':{k:round(after.get(k,0)-r['before_usage'].get(k,0),6) for k in ('api_requests','total_tokens','known_cost_usd')},
                    'bounded_final_packet':'original_evidence' in payload,
                    'calls':r.get('decision',{}).get('calls',[])})
            last=json.loads(receipts[-1]['messages'][-1]['content']) if receipts else {}
            visible=last.get('original_evidence',last.get('state',{}).get('evidence_memory',{}))
            case[arm]={'errors':{k:v for k,v in state['observations'].items() if k.startswith('error_')},
                'stored_passages':len(state['evidence']),'final_visible_passages':len(visible),
                'stored_chapters':sorted({v['chapter_index'] for v in state['evidence'].values()}),
                'budget_final_delivery':state.get('budget_final_delivery',False),'requests':requests}
            refs=CENSUS_REFS if row['id']=='full_census' else ['c1835p54','c1836p29','c1841p0'] if row['id']=='story_arc_cached' else []
            if refs:case[arm]['key_proof_memory']={ref:{'stored':ref in state['evidence'],'visible':ref in visible} for ref in refs}
        cases.append(case)
    result={'mode':'offline_no_api','cases':cases};write_json(EXPERIMENT/'execution-audit.json',result)
    return result


if __name__=='__main__':
    data=audit()
    print(json.dumps({'mode':data['mode'],'cases':len(data['cases'])}))
