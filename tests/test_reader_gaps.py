import json
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase
from unittest.mock import patch

from src.core.pipelines.novel.reader_harness import Harness,Limits
from src.core.pipelines.novel.usage import request_started,record_usage


class GapFixture(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.conn=sqlite3.connect(':memory:');self.conn.row_factory=sqlite3.Row;self.addCleanup(self.conn.close)
        self.conn.executescript('CREATE TABLE chapters(chapter_index INTEGER,title TEXT,content TEXT,summary TEXT,key_events TEXT);'
            'CREATE TABLE chapter_people(chapter_index INTEGER,name TEXT,aliases TEXT,role TEXT);')
        self.conn.executemany('INSERT INTO chapters VALUES (?,?,?,?,?)',[
            (1,'开端','旧证据。','旅途开始。','[]'),
            (2,'过程','\n'.join(['顾青寻找线索。'*3 for _ in range(15)])+'\n顾青最后获救，没有死。','顾青寻找线索。','[]'),
            (3,'归来','顾青最终获救，回来告别。','顾青最终获救。','[]')])
        self.conn.execute("INSERT INTO chapter_people VALUES (3,'顾青','[]','来客')")

    def engine(self,**kwargs):return Harness(self.conn,'unused',self.root,'book','顾青后来怎样？',**kwargs)


class GapAcquisitionTest(GapFixture):

    def test_required_unread_source_is_acquired_without_fact_inference(self):
        h=self.engine();h.state['required_chapter_ids']=[3]
        with patch('src.core.pipelines.novel.reader_harness.completion',side_effect=AssertionError('No model')) as paid:
            result=h.fill_evidence_gaps(final=True)
        paid.assert_not_called();self.assertIn('c3p0',result['added_passages'])
        self.assertEqual(h.state['evidence']['c3p0']['text'],'顾青最终获救，回来告别。')
        self.assertEqual(result['unread_required_chapters'],[])
        self.assertNotIn('confirmed_dead',json.dumps(h.state,ensure_ascii=False))

    def test_saved_scan_cursor_advances_without_resetting_range_or_terms(self):
        h=self.engine(limits=Limits(max_gap_page_chars=200))
        args={'start':2,'end':2,'terms':['顾青'],'max_chars':200}
        h.execute({'id':'scan_first','tool':'scan','arguments':args})
        cursor=h.state['observations']['scan_first']['next_cursor'];self.assertIsInstance(cursor,int)
        result=h.fill_evidence_gaps(final=True)
        first=h.state['gap_retrieval']['attempts'][0]
        self.assertEqual(first['arguments']['cursor'],cursor)
        self.assertEqual((first['arguments']['start'],first['arguments']['end'],first['arguments']['terms']),(2,2,['顾青']))
        self.assertIn('c2p15',h.state['evidence'])
        size=len(h.state['steps']);h.fill_evidence_gaps(final=True);self.assertEqual(len(h.state['steps']),size)

    def test_explicit_gap_looks_up_index_then_reads_source(self):
        h=self.engine();result=h.fill_evidence_gaps({'retrieval_gaps':[{'query':'顾青 最终'}]},final=True)
        self.assertIn('c3p0',h.state['evidence']);self.assertEqual(result['pending_requests'],[])
        self.assertEqual([r['tool'] for r in h.state['gap_retrieval']['attempts']],['search','read'])

    def test_legacy_unresolved_acquisition_gap_is_also_searched(self):
        h=self.engine();h.fill_evidence_gaps({'unresolved':['顾青的结局缺少原文核对。']},final=True)
        self.assertTrue(h.state['gap_retrieval']['requests']);self.assertIn('c3p0',h.state['evidence'])

    def test_scope_exclusion_does_not_read_or_resolve_outside_evidence(self):
        h=self.engine(scope={'start':1,'end':2})
        result=h.fill_evidence_gaps({'retrieval_gaps':[{'refs':['c3p0']}]},final=True)
        self.assertNotIn('c3p0',h.state['evidence']);self.assertEqual(result['pending_requests'][0]['outside_scope'],[3])

    def test_caps_leave_explicit_unfinished_gap_and_prevent_repeated_work(self):
        h=self.engine(limits=Limits(max_gap_steps=1,max_gap_page_chars=200,max_gap_source_chars=200))
        result=h.fill_evidence_gaps({'retrieval_gaps':[{'refs':['c2p15']}]},final=True)
        self.assertEqual(result['stop_reason'],'local_step_limit');self.assertTrue(result['pending_requests'])
        self.assertNotIn('c2p15',h.state['evidence']);self.assertLessEqual(h.state['source_chars'],200)
        steps=len(h.state['steps']);h.fill_evidence_gaps(final=True);self.assertEqual(len(h.state['steps']),steps)

    def test_zero_hit_lookup_does_not_become_a_zero_fact_count(self):
        h=self.engine();result=h.fill_evidence_gaps({'retrieval_gaps':[{'query':'不存在的信号'}]},final=True)
        self.assertEqual([r['arguments']['mode'] for r in h.state['gap_retrieval']['attempts']],['index','original'])
        self.assertTrue(result['pending_requests']);self.assertEqual(result['added_passages'],[])

    def test_nonadvancing_page_stops_and_is_not_repeated(self):
        h=self.engine();h.state['required_chapter_ids']=[3]
        with patch.object(h.tools,'run',return_value={'passages':{},'passage_ids':[],'next_cursor':0,'fully_read':[]}):
            result=h.fill_evidence_gaps(final=True)
            self.assertEqual(result['stop_reason'],'non_advancing_cursor')
            steps=len(h.state['steps']);h.fill_evidence_gaps(final=True);self.assertEqual(len(h.state['steps']),steps)


class GapFinalGateTest(GapFixture):
    def run_final_gate(self,max_calls):
        h=self.engine(limits=Limits(max_calls=max_calls));responses=iter([
            {'action':'execute','calls':[{'id':'initial','tool':'read','arguments':{'chapter_ids':[1]}}]},
            {'action':'answer','answer':'旧结论','citations':['c1p0'],'required_chapter_ids':[3]},
            {'action':'answer','answer':'补检后的结论','citations':['c3p0'],'required_chapter_ids':[3]}])
        def model(*args,**kwargs):
            request_started();record_usage('gpt-6.1-sol',{'input_tokens':10,'output_tokens':10})
            return json.dumps({'goal':'核对结局','plan':['查原文'],'coverage':'targeted','unresolved':[],**next(responses)})
        with patch('src.core.pipelines.novel.reader_harness.completion',side_effect=model):result=h.run()
        return h,result

    def test_new_evidence_requires_new_review_instead_of_publishing_old_answer(self):
        h,result=self.run_final_gate(3)
        self.assertEqual(result['response'],'补检后的结论');self.assertEqual(h.meter.summary()['api_requests'],3)

    def test_model_call_cap_does_not_allow_a_stale_final_answer(self):
        h,result=self.run_final_gate(2)
        self.assertEqual(result['harness']['outcome'],'budget_exhausted')
        self.assertNotEqual(result['response'],'旧结论');self.assertIn('c3p0',h.state['evidence'])
        self.assertEqual(h.meter.summary()['api_requests'],2)

    def test_checkpoint_with_new_source_invalidates_stale_pending_answer(self):
        checkpoint=self.root/'resume.json';h=self.engine(checkpoint=checkpoint)
        h.state['pending_final']={'action':'answer','answer':'旧结论'}
        h.state['required_chapter_ids']=[3];h.fill_evidence_gaps(final=True)
        self.assertTrue(h.state['gap_recheck_required'])
        resumed=self.engine(checkpoint=checkpoint)
        def model(*args,**kwargs):
            request_started();record_usage('gpt-6.1-sol',{'input_tokens':10,'output_tokens':10})
            return json.dumps({'goal':'核对','plan':[],'action':'answer','answer':'重新核对完成','citations':['c3p0'],'unresolved':[]})
        with patch('src.core.pipelines.novel.reader_harness.completion',side_effect=model):result=resumed.run()
        self.assertEqual(result['response'],'重新核对完成')
        self.assertFalse(resumed.state['gap_recheck_required'])
