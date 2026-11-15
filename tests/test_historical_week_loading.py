"""Actual reader/poll/Tk path against a read-only copy of the 49 historical runs."""
from datetime import datetime,timezone
import json,sqlite3,threading,time,tkinter as tk,unittest
from pathlib import Path
from types import MethodType,SimpleNamespace
from unittest.mock import Mock,patch
from mini_hq.config import ROOT,load_config,load_operations
from mini_hq.store import Store
from mini_hq.activity_ui import PresentationReader
from mini_hq.operations_ui import OperationsBoard
from mini_hq.gui import Application
from ui_helpers import wait_for

WORK=ROOT.parent if ROOT.name=='stage' else ROOT/'runtime/historical_week_loading_2026_11_03'
PROJECT=WORK.parents[1]
NOW=datetime(2026,11,4,4,38,tzinfo=timezone.utc)  # Reporting Week 9 in existing calendar.

class HistoricalWeekLoadingTests(unittest.TestCase):
    def setUp(self):
        self.store=Store.__new__(Store)
        self.store.directory=PROJECT/'runtime';self.store.lock=threading.RLock()
        self.store.db=sqlite3.connect((WORK/'history_copy/mini_hq.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True,check_same_thread=False)
        self.store.db.row_factory=sqlite3.Row;self.store.db.execute('PRAGMA query_only=ON')
        self.original=self.store.rows('SELECT * FROM runs ORDER BY id')
        self.assertEqual(len(self.original),49)
        self.app,self.workflows=load_config();self.app.update(season=2026,week=9)
        self.assertEqual(self.app.get('display_period_mode','automatic'),'automatic')
        self.operations=load_operations()
        self.controller=SimpleNamespace(store=self.store,thread=None,accepting=True,
            operations={o['id']:o for o in self.operations},workflows={w['id']:w for w in self.workflows})
        self.clock=patch('mini_hq.activity_ui.datetime',SimpleNamespace(now=lambda *a:NOW));self.clock.start()
        self.reader=PresentationReader(self.store,self.operations,self.app,self.controller)
        self.root=tk.Tk();self.root.withdraw();Application._style(SimpleNamespace(root=self.root))
        self.errors=[];self.root.report_callback_exception=lambda *a:self.errors.append(repr(a[1]))
        self.ui=SimpleNamespace(root=self.root,app=self.app,controller=self.controller,view_reader=self.reader,
            closing=False,view_dirty=True,last_view_request=0,activity_center=None,dashboard=None,
            operations_board=None,presentation=None,automation_copy=tk.StringVar(self.root),render=Mock(),
            last_gc=time.monotonic(),poll_callback=None)
        self.ui.request_presentation=MethodType(Application.request_presentation,self.ui)
        self.ui._poll=MethodType(Application._poll,self.ui)
        self.board=OperationsBoard(self.ui);self.ui.operations_board=self.board
        self.captures=[]

    def tearDown(self):
        self.ui.closing=True
        if self.ui.poll_callback:self.root.after_cancel(self.ui.poll_callback)
        self.board.close();self.reader.close();self.root.update_idletasks();self.root.destroy()
        self.assertEqual(self.store.rows('SELECT * FROM runs ORDER BY id'),self.original)
        self.store.db.close();self.clock.stop()

    def test_automatic_app_repeated_historical_selection_renders_board_and_advanced_details(self):
        self.ui._poll()
        detail=None
        for week in (8,9,8,9,8,1,9,8):
            with self.subTest(week=week):
                self.board.manual_week_selector.set(f'2026 Week {week}')
                started=time.monotonic()
                wait_for(self.root,lambda:self.board.payload is not None and self.board.payload['parameters']['week']==week)
                self.assertTrue(all('Loading' not in self.board.tree.set(op['id'],'status') for op in self.board.operations if self.board.tree.exists(op['id'])))
                if detail is None:detail=self.board.open_details()
                for identifier in ('refresh_weekly_data','build_consensus_rankings'):
                    detail.choose(identifier)
                    wait_for(self.root,lambda:detail.payload is not None and detail.payload['selected']['operation']['id']==identifier and detail.payload['parameters']['week']==week)
                    selected=detail.payload['selected'];history=selected['history']['runs']
                    matching={r['id'] for r in self.original if json.loads(r['parameters']).get('season')==2026 and json.loads(r['parameters']).get('week')==week}
                    ids={r['run_id'] for r in history}
                    if identifier=='refresh_weekly_data':
                        expected={r['id'] for r in self.original if r['id'] in matching and r['operation_id']==identifier}
                        self.assertEqual(ids,expected)
                    else:
                        # Historical automatic visuals retain their recorded data-parent IDs.
                        self.assertTrue(ids<=matching)
                        self.assertEqual(bool(ids),week in (8,9))
                    self.assertEqual(set(detail.history_tree.get_children()),{str(i) for i in ids})
                    for run in history:self.assertEqual((run['season'],run['reporting_week']),(2026,week))
                    if history:
                        detail.selected_run=history[-1]['run_id'];self.ui.request_presentation(force=True)
                        wait_for(self.root,lambda:detail.payload['selected']['run_detail'] is not None and detail.payload['selected']['run_detail']['run']['id']==detail.selected_run)
                    else:
                        self.assertIsNone(selected['run_detail'])
                        self.assertIn('No retained executions',detail.empty.cget('text'))
                for row in self.board.payload['rows']:
                    if week!=9:self.assertEqual(row['table']['next_run'],'—')
                    if week==1:
                        self.assertEqual(row['run_count'],0)
                        self.assertIsNone(row['table']['run_time_seconds'])
                        self.assertIsNone(row['current'])
                self.assertEqual(self.app['week'],9)
                self.assertEqual(self.errors,[])
                self.captures.append(dict(week=week,completed_seconds=time.monotonic()-started,
                    board_parameters=self.board.payload['parameters'],advanced_operation=detail.selected(),
                    advanced_ids=list(detail.history_tree.get_children())))
        (WORK/'native_history_loading_evidence.json').write_text(json.dumps(self.captures,indent=2),encoding='utf-8')

    def test_reader_preserves_selected_request_and_automatic_global_period(self):
        # Opening the Board already submitted the existing initial read.
        if self.reader.future is not None:
            self.reader.future.result(timeout=5);self.reader.poll()
        for week in (8,9,8,1):
            request=dict(parameters=dict(season=2026,week=week),mode='real',operation_id='refresh_weekly_data',history_before=None,include_legacy=False,run_id=None)
            expected=json.loads(json.dumps(request));start=time.monotonic()
            self.assertTrue(self.reader.request(board=request))
            while not self.reader.future.done():
                self.assertLess(time.monotonic()-start,5)
                time.sleep(.005)
            result=self.reader.poll()
            self.assertEqual(request,expected)
            self.assertEqual(result['board'],expected)
            self.assertEqual(result['board_view']['parameters'],expected['parameters'])
            self.assertEqual(result['display_period']['week'],9)
