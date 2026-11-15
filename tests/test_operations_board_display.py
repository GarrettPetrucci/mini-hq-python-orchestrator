"""Focused board formatting/context checks; disposable fixtures only."""
import tkinter as tk
import unittest
from mini_hq.board_presenter import board_timestamp,board_context_label,production_table_fields
from mini_hq.gui import Application
from test_operations_board import BoardFixture
from ui_helpers import wait_for


class BoardFormattingTests(unittest.TestCase):
    def test_weekday_examples_and_utc_date_boundary(self):
        self.assertEqual(board_timestamp('2026-10-23T06:18:00+00:00'),'Fri, Oct 23 · 2:18 AM')
        self.assertEqual(board_timestamp('2026-10-27T13:00:00+00:00'),'Tue, Oct 27 · 9:00 AM')
        self.assertEqual(board_timestamp('2026-10-24T01:00:00+00:00'),'Fri, Oct 23 · 9:00 PM')

    def test_eastern_spring_and_fall_dst_transitions(self):
        for value,expected in [
            ('2026-03-08T06:30:00+00:00','Sun, Mar 8 · 1:30 AM'),
            ('2026-03-08T07:30:00+00:00','Sun, Mar 8 · 3:30 AM'),
            ('2026-11-01T05:30:00+00:00','Sun, Nov 1 · 1:30 AM'),
            ('2026-11-01T06:30:00+00:00','Sun, Nov 1 · 1:30 AM'),
            ('2026-11-03T14:00:00+00:00','Tue, Nov 3 · 9:00 AM')]:
            with self.subTest(value=value):self.assertEqual(board_timestamp(value),expected)

    def test_missing_invalid_and_timezone_ambiguous_timestamps(self):
        self.assertIsNone(board_timestamp(None))
        for value in ('Unknown','not a timestamp','2026-10-23T06:18:00'):
            self.assertEqual(board_timestamp(value),'Unconfirmed')

    def test_context_is_selected_reporting_week(self):
        parameters=dict(season=2026,week=7,completed_game_week=6,reporting_week=8)
        self.assertEqual(board_context_label(parameters),'2026 SEASON · WEEK 07')
        parameters.update(season=2027,week=1)
        self.assertEqual(board_context_label(parameters),'2027 SEASON · WEEK 01')

    def test_table_formatting_preserves_sort_keys_and_non_date_states(self):
        row=dict(production_capable=True,active=[])
        due='2026-10-27T13:00:00+00:00';start='2026-10-23T06:18:00+00:00'
        scheduler=dict(enabled=True,observed=True,paused=False,draining=False,next_eligibility=due)
        fields=production_table_fields(row,None,dict(started_at=start),scheduler)
        self.assertEqual(fields['last_ran'],'Fri, Oct 23 · 2:18 AM')
        self.assertEqual(fields['next_run'],'Tue, Oct 27 · 9:00 AM')
        self.assertEqual((fields['last_sort'],fields['next_sort']),(start,due))
        self.assertEqual(fields['status'],'Unknown')
        for changes,label in [(dict(enabled=False),'Disabled'),(dict(paused=True),'Not scheduled'),(dict(observed=False),'Unconfirmed')]:
            fields=production_table_fields(row,None,None,dict(scheduler,**changes))
            self.assertEqual(fields['next_run'],label);self.assertEqual(fields['last_ran'],'No real run')
        self.assertEqual(production_table_fields(dict(row,production_capable=False),None,None,scheduler)['next_run'],'Not scheduled')


class BoardContextWidgetTests(BoardFixture):
    def test_header_refresh_and_full_timestamps_in_existing_details(self):
        self.app.update(season=2026,week=7)
        self.store.set_setting('option1_automation_enabled',True)
        self.seed(started_at='2026-10-23T06:18:21+00:00')
        root=tk.Tk();root.withdraw()
        app=Application(root,self.app,self.workflows,self.controller,self.store)
        try:
            app.open_operations_board();board=app.operations_board
            wait_for(root,lambda:len(board.rows)==14)
            self.assertEqual(board.period_label.cget('text'),'2026 SEASON · WEEK 07')
            detail=board.open_details();root.update()
            board.apply_snapshot(self.payload())
            self.assertIn('2026 · 02:18:21 AM EDT',detail.summary.cget('text'))
            self.assertIn('2026 · 09:00:00 AM EDT',detail.summary.cget('text'))
            self.assertEqual(root.tk.splitlist(board.tree.cget('columns')),board.columns)
            self.app.update(season=2027,week=1);board.refresh()
            self.assertEqual(board.period_label.cget('text'),'2027 SEASON · WEEK 01')
            board.apply_snapshot(self.payload(2))
            self.assertEqual(board.period_label.cget('text'),'2027 SEASON · WEEK 01')
            # Repeated fall hour is unambiguous in full details, despite compact equality.
            for stamp,zone in [('2026-11-01T05:30:00+00:00','EDT'),('2026-11-01T06:30:00+00:00','EST')]:
                payload=self.payload();payload['selected']['row']['table']['last_sort']=stamp
                board.apply_snapshot(payload)
                self.assertIn('01:30:00 AM '+zone,detail.summary.cget('text'))
        finally:app.close()
