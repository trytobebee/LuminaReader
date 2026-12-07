import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import patch

from src.core.pipelines.novel.index_ablation import legacy_index,backup
from src.core.pipelines.novel.compact_index import index_path,source_rows
from src.core.pipelines.novel.compact_harness import CompactHarness


class LegacyAdapterTest(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.database=self.root/'book.db'
        self.conn=sqlite3.connect(self.database);self.conn.row_factory=sqlite3.Row;self.addCleanup(self.conn.close)
        self.conn.executescript('CREATE TABLE chapters(chapter_index INTEGER,title TEXT,content TEXT,summary TEXT,key_events TEXT);'
            'CREATE TABLE chapter_people(chapter_index INTEGER,name TEXT,aliases TEXT,role TEXT);')
        self.conn.execute('INSERT INTO chapters VALUES (?,?,?,?,?)',(1738,'旧章','三位宗师断臂，活着退去。\n另两人生死未知。','三人断臂，两人生死未明。',json.dumps(['三人受伤'],ensure_ascii=False)))
        self.conn.execute('INSERT INTO chapter_people VALUES (?,?,?,?)',(1738,'甲','["甲某"]','伤者'));self.conn.commit()
        legacy_index(self.database,1738,1738)

    def engine(self):return CompactHarness(self.conn,'',self.root/'jobs','test','伤者是否死去？',scope={'start':1738,'end':1738})

    def test_lossless_fields_without_new_semantic_index_or_invented_provenance(self):
        with sqlite3.connect(index_path(self.database)) as db:
            kinds={r[0] for r in db.execute('SELECT DISTINCT kind FROM records')}
            payload=json.loads(db.execute('SELECT payload FROM chapters').fetchone()[0])
            manifest=json.loads(db.execute("SELECT value FROM meta WHERE key='manifest'").fetchone()[0])
        self.assertEqual(kinds,{'phase','person','event'})
        self.assertEqual(payload['summary'],'三人断臂，两人生死未明。')
        self.assertEqual(payload['events'][0]['action'],'三人受伤')
        self.assertEqual(payload['events'][0]['refs'],[])
        self.assertEqual(payload['characters'][0]['role'],'伤者')
        self.assertEqual(manifest['source_revision'],hashlib.sha256(json.dumps(source_rows(self.database,1738,1738),ensure_ascii=False).encode()).hexdigest())
        before=index_path(self.database).read_bytes();legacy_index(self.database,1738,1738)
        self.assertEqual(index_path(self.database).read_bytes(),before)

    def test_missing_ledger_does_not_mean_zero_and_localization_is_raw(self):
        with patch('src.core.pipelines.novel.reader_harness.completion',side_effect=AssertionError('offline')):
            engine=self.engine()
            ledger=engine.tools.tool_get_outcomes({},engine.state)
            self.assertIs(ledger['available'],False);self.assertIs(ledger['all_records'],False)
            result=engine.tools.tool_get_evidence({'record_ids':['c1738_e1']},engine.state)
        self.assertTrue(result['passages'])
        self.assertTrue(all(p['chapter_index']==1738 for p in result['passages'].values()))
        self.assertEqual(engine.view()['knowledge_scope']['capabilities'],['event','person','phase'])

    def test_complete_raw_coverage_can_replace_missing_ledger(self):
        engine=self.engine()
        self.assertEqual(engine.validate_final({'action':'answer','answer':'三人受伤，另两人未知。',
            'citations':['c1738p0'],'evidence_requirements':['complete_census']}),['c1738p0'])

    def test_backup_does_not_replace_existing_snapshot(self):
        target=self.root/'copy.db';backup(self.database,target);before=target.read_bytes()
        self.conn.execute("UPDATE chapters SET summary='后续修改'");self.conn.commit();backup(self.database,target)
        self.assertEqual(before,target.read_bytes())
