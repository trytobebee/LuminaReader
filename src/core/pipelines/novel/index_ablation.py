"""Lossless shape adapter for existing V1 fields. No model or new book facts."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from .compact_index import initialize,passages,put_record,source_rows,index_path,connect


def backup(source,target):
    target=Path(target);target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():return
    with closing(sqlite3.connect('file:'+str(Path(source).resolve())+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def legacy_index(database,start=1738,end=1841):
    target=index_path(database)
    if target.exists():return
    rows=source_rows(database,start,end)
    revision=hashlib.sha256(json.dumps(rows,ensure_ascii=False).encode()).hexdigest()
    initialize(target)
    with closing(connect(database)) as source,closing(connect(target)) as db:
        for ref,p in passages(rows).items():
            db.execute('INSERT INTO passages VALUES (?,?,?,?,?)',(ref,p['chapter_index'],p['title'],p['text'],hashlib.sha256(p['text'].encode()).hexdigest()))
        for row in source.execute('SELECT chapter_index,title,summary,key_events FROM chapters WHERE chapter_index BETWEEN ? AND ? ORDER BY chapter_index',(start,end)):
            chapter=row['chapter_index'];events=json.loads(row['key_events'] or '[]')
            if not isinstance(events,list) or any(not isinstance(e,str) for e in events):
                raise ValueError('Legacy adapter requires existing list-of-text event fields; no semantic conversion')
            people=[{'name':p['name'],'aliases':json.loads(p['aliases'] or '[]'),'role':p['role'],'refs':[],
                     'source_chapter_ids':[chapter],'epistemic':'legacy_analysis'}
                    for p in source.execute('SELECT name,aliases,role FROM chapter_people WHERE chapter_index=? ORDER BY name',(chapter,))]
            mapped=[{'id':f'e{n}','action':e,'result':'','refs':[], 'participants':[],
                     'source_chapter_ids':[chapter],'epistemic':'legacy_analysis'} for n,e in enumerate(events,1)]
            payload={'chapter_index':chapter,'summary':row['summary'] or '', 'events':mapped,'characters':people}
            db.execute('INSERT INTO chapters VALUES (?,?)',(chapter,json.dumps(payload,ensure_ascii=False)))
            put_record(db,f'c{chapter}_chapter',chapter,'phase',{'label':row['title'],'summary':row['summary'] or '',
                'refs':[],'source_chapter_ids':[chapter],'epistemic':'legacy_analysis'})
            for n,item in enumerate(people,1):put_record(db,f'c{chapter}_person{n}',chapter,'person',item)
            for item in mapped:put_record(db,f'c{chapter}_'+item['id'],chapter,'event',item)
        manifest={'version':'legacy-index-shape-adapter-1','protocol':'legacy-existing-fields-1','index_family':'legacy',
            'status':'published','source_revision':revision,'start':start,'end':end,'processed_chapters':[r['chapter_index'] for r in rows],
            'chapter_count':len(rows),'coverage_method':'existing_V1_chapter_analysis',
            'adapter_policy':'existing summary/events/people copied without semantic additions; no paragraph-level claim provenance',
            'missing_indexes':['cross_chapter_arcs','causal_links','typed_states','outcomes','clue_threads']}
        db.execute("INSERT INTO meta VALUES ('manifest',?)",(json.dumps(manifest,ensure_ascii=False),));db.commit()
