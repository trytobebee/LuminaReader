from copy import deepcopy
import json
import sqlite3
from unittest import TestCase

from src.core.pipelines.novel.reader_context import memory,catalog_projection,bounded_observations,source_observation
from src.core.pipelines.novel.reader_tools import ReaderTools


class ContextRetentionTest(TestCase):
    def test_bootstrap_hints_cannot_evict_later_negative_and_conflicting_evidence(self):
        data={f'c1p{n}':{'chapter_index':1,'text':'沿路观景，车队继续前行。'*4} for n in range(120)}
        data.update({'c9p0':{'chapter_index':9,'text':'客人没有死，后来被救下。'},
            'c9p1':{'chapter_index':9,'text':'前文写境界下降到了六品中期。'},
            'c10p0':{'chapter_index':10,'text':'后文写境界下降到了七品中期。'}})
        original=deepcopy(data);selected=memory(data,'客人的结局与境界',800,list(data)[:120])
        self.assertTrue({'c9p0','c9p1','c10p0'}<=selected.keys())
        self.assertEqual(data,original)
        self.assertLessEqual(sum(len(v['text']) for v in selected.values()),800)
        self.assertTrue(all(v['text']==data[r]['text'] for r,v in selected.items()))

    def test_explicit_source_requests_retain_identity_alongside_state(self):
        data={f'c1p{n}':{'chapter_index':1,'text':'一位不知名来客路过。'*5} for n in range(30)}
        data['c8p0']={'chapter_index':8,'text':'来人报上姓名：顾青。'}
        data['c8p1']={'chapter_index':8,'text':'他获救，仍然活着。'}
        selected=memory(data,'这位来客后来如何',500,list(data)[:30],focus_refs=['c8p0','c8p1'])
        self.assertTrue({'c8p0','c8p1'}<=selected.keys())

    def test_latest_catalog_page_survives_large_later_observations(self):
        page={'chapters':[{'chapter_index':i,'title':f'章{i}','summary_hint':'摘要'*70} for i in range(80)],'total':80,'next_offset':None}
        values={'catalog':page,'later':{'records':['长记录'*3000]},'source':{'passages':{},'passage_ids':[f'c1p{n}' for n in range(1000)]}}
        shown=bounded_observations(values,source_observation,5000)
        self.assertIn('catalog',shown)
        self.assertIsNotNone(shown['catalog']['next_offset'])
        self.assertEqual(shown['catalog']['next_offset'],len(shown['catalog']['chapters']))
        self.assertEqual(len(values['catalog']['chapters']),80)


class CatalogCursorTest(TestCase):
    def test_variable_length_pages_cover_range_once_and_preserve_scope(self):
        conn=sqlite3.connect(':memory:');conn.row_factory=sqlite3.Row;self.addCleanup(conn.close)
        conn.execute('CREATE TABLE chapters(chapter_index INTEGER,title TEXT,content TEXT,summary TEXT,key_events TEXT)')
        conn.executemany('INSERT INTO chapters VALUES (?,?,?,?,?)',[(i,'章节'+str(i),'原文','摘要内容'*50,'[]') for i in range(1,105)])
        tool=ReaderTools(conn,None);args={'start':12,'end':91,'limit':80};seen=[];pages=0
        while True:
            page=tool.tool_catalog(args,{})
            self.assertLess(len(json.dumps(page,ensure_ascii=False)),5000)
            self.assertLessEqual(len(page['chapter_ids']),24)
            seen.extend(page['chapter_ids']);pages+=1
            if page['next_offset'] is None:break
            self.assertGreater(page['next_offset'],args.get('offset',0))
            args=page['next_call']['arguments']
            self.assertEqual((args['start'],args['end']),(12,91))
        self.assertEqual(seen,list(range(12,92)));self.assertGreater(pages,1)

    def test_projection_of_cached_last_page_keeps_absolute_offset(self):
        old={'chapters':[{'chapter_index':n,'title':'长标题'*20,'summary_hint':'内容'*90} for n in range(51,101)],
            'chapter_ids':list(range(51,101)),'total':100,'next_offset':None}
        page=catalog_projection(old)
        self.assertEqual(page['offset'],50)
        self.assertEqual(page['next_offset'],50+len(page['chapter_ids']))
