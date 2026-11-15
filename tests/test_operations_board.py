"""Stage 2 projection and bounded Tk widget tests over disposable fixture state."""
from datetime import datetime,timezone
import json
from pathlib import Path
import threading
import time
import tkinter as tk
from unittest.mock import Mock,patch

from test_activity import ActivityFixture,NOW
from ui_helpers import wait_for
from mini_hq.monitoring import activity_snapshot,operations_board_snapshot,operation_history
from mini_hq.board_presenter import board_sections
from mini_hq.gui import Application
from mini_hq.config import ROOT


class BoardFixture(ActivityFixture):
    def payload(self,option=1,now=NOW,observed=True,**fields):
        request=dict(parameters=dict(season=2026,week=7),mode='real',operation_id=self.operations[option-1]['id'],
                     history_before=None,include_legacy=False,run_id=None)
        request.update(fields)
        snapshot=activity_snapshot(self.store,self.operations,self.app,self.observed if observed else None,now)
        return operations_board_snapshot(self.store,self.operations,request,self.app,snapshot,now)

    def cache(self,option,**fields):
        evidence=dict(verified=True,season=2026,week=7,publications=[])
        evidence.update(fields)
        self.store.execute('INSERT OR REPLACE INTO operation_inspections VALUES(?,?,?,?,?,?,?)',
            (self.operations[option-1]['id'],2026,7,evidence.get('phase') or '',None,NOW.isoformat(),json.dumps(evidence)))


class BoardProjectionTests(BoardFixture):
    def test_all_operations_capabilities_and_assignments(self):
        result=self.payload()
        self.assertEqual([r['option'] for r in result['rows']],list(range(1,15)))
        self.assertEqual([r['option'] for r in result['rows'] if r['production_capable']],[1])
        self.assertEqual([r['employee'] for r in result['rows'][:2]],['Abby','Abby'])
        self.assertTrue(all(r['status']=='DISABLED' for r in result['rows'][1:]))

    def test_strict_verification_same_as_stage1_and_separate_freshness(self):
        verified=self.seed()
        self.seed(mode='read_only');self.seed(mode='demo')
        self.seed(result=json.dumps(dict(execution_verified=1,execution_state='completed')))
        result=self.payload()
        row=result['selected']['row']
        self.assertEqual(row['last_verified_execution'],self.store.run(verified)['ended_at'])
        self.assertEqual(result['selected']['last_attempt']['mode'],'REAL')
        self.assertFalse(result['selected']['last_real']['verified'])
        self.assertEqual(row['freshness'],'Unknown')
        text=json.dumps(board_sections(result)['overview'])
        self.assertIn('Unknown',text);self.assertNotIn('Verified real execution',text)
        self.assertIn('Last real execution start',text);self.assertIn('Last evidence check',text)

    def test_inspection_and_demo_completions_never_populate_real_completion(self):
        self.seed(mode='read_only');self.seed(mode='demo')
        selected=self.payload()['selected']
        self.assertEqual(selected['row']['last_verified_execution'],'Unknown')
        self.assertIsNone(selected['last_real'])
        self.assertEqual(selected['last_attempt']['mode'],'DEMO')

    def test_period_semantics_and_phase(self):
        self.assertIn('Completed game Week 6',json.dumps(board_sections(self.payload())['overview']))
        self.assertIn('Season-wide master; no execution week',json.dumps(board_sections(self.payload(2))['overview']))
        text=json.dumps(board_sections(self.payload(11))['overview'])
        self.assertIn('Reporting Week 7',text);self.assertNotIn('Completed game Week',text)
        text=json.dumps(board_sections(self.payload(4,parameters=dict(season=2026,week=7,phase='SATURDAY')))['overview'])
        self.assertIn('SATURDAY',text)

    def test_only_real_observed_running_employee_is_working(self):
        self.seed(option=1,state='QUEUED')
        self.seed(option=2,state='WAITING_FOR_DEPENDENCY')
        self.seed(option=3,mode='read_only',state='RUNNING')
        self.seed(option=7,mode='demo',state='RUNNING')
        for row in self.payload()['rows']:
            if row['current']:self.assertNotEqual(row['current']['employee_activity'],'Working')
        self.store.execute("UPDATE runs SET state='RUNNING',started_at=? WHERE operation_id=?",(NOW.isoformat(),self.operations[0]['id']))
        self.assertEqual(self.payload()['rows'][0]['current']['employee_activity'],'Working')
        self.assertNotEqual(self.payload(observed=False)['rows'][0]['current']['employee_activity'],'Working')

    def test_effective_scheduling_pause_drain_unknown_and_dst(self):
        self.store.set_setting('option1_automation_enabled',True)
        result=self.payload(now=datetime(2026,10,25,18,tzinfo=timezone.utc))
        text=json.dumps(board_sections(result)['schedule'])
        self.assertIn('Tuesday 09:00 America/New_York',text);self.assertIn('Oct 27',text)
        self.assertIn('execution',text)
        self.observed.paused=True
        self.assertIn('Paused',json.dumps(board_sections(self.payload())['schedule']))
        self.observed.paused=False;self.observed.draining=True
        self.assertIn('Draining',json.dumps(board_sections(self.payload())['schedule']))
        self.observed.draining=False
        text=json.dumps(board_sections(self.payload(observed=False))['schedule'])
        self.assertIn('Unknown',text);self.assertIn('unconfirmed',text)
        text=json.dumps(board_sections(self.payload(now=datetime(2026,11,2,18,tzinfo=timezone.utc)))['schedule'])
        self.assertIn('Nov 03',text);self.assertIn('EST',text)

    def test_unavailable_calendar_never_hardcodes_an_execution(self):
        self.store.set_setting('option1_automation_enabled',True)
        self.app['source_project']=str(self.directory/'missing')
        result=self.payload()
        self.assertIsNone(result['scheduler']['next_eligibility'])
        self.assertIn('Calendar eligibility unavailable',json.dumps(board_sections(result)['schedule']))

    def test_generic_demo_schedule_does_not_enable_production(self):
        config=dict(enabled=True,mode='demo',interval_minutes=60,weekdays=list(range(7)))
        self.store.execute('UPDATE operation_schedules SET config=?,last_checked=? WHERE operation_id=?',
            (json.dumps(config),NOW.isoformat(),self.operations[1]['id']))
        result=self.payload(2)
        self.assertFalse(result['selected']['row']['production_capable'])
        text=json.dumps(board_sections(result)['schedule'])
        self.assertIn('Disabled',text);self.assertIn('demo',text);self.assertIn('SEPARATE INSPECTION',text)

    def test_authoritative_dependencies_only_and_missing_evidence(self):
        self.assertEqual(self.payload(5)['selected']['dependencies'],[])
        deps=self.payload(4)['selected']['dependencies']
        self.assertEqual([d['option'] for d in deps],[3]);self.assertIn('Unknown',deps[0]['status'])
        self.cache(3,phase='SATURDAY')
        deps=self.payload(4,parameters=dict(season=2026,week=7,phase='SATURDAY'))['selected']['dependencies']
        self.assertEqual(deps[0]['status'],'Authenticated saved output')
        self.assertIsInstance(deps[0]['evidence'],str)
        self.cache(11,verified=1)
        self.assertIn('Unknown',self.payload(12)['selected']['dependencies'][0]['status'])

    def test_website_stages_distinct_and_legacy_not_reassigned(self):
        self.cache(14,website_tracking=dict(producer_authenticated='Authenticated fixture',sync_approved='Exact fixture approval',
                                          local_synchronized='Synchronized fixture',deployment_requested='Not requested',deployment_verified='Unknown'))
        sections=board_sections(self.payload(14))['website']
        self.assertEqual(len(sections),7)
        self.assertIn('Synchronized fixture',json.dumps(sections));self.assertIn('Unknown',json.dumps(sections))
        legacy=json.dumps(board_sections(self.payload(13))['website'])
        self.assertIn('Legacy static website',legacy);self.assertNotIn('Synchronized fixture',legacy)

    def test_bounded_history_all_modes_periods_and_unattributed_legacy(self):
        identifiers={self.seed(mode=('real','read_only','demo')[i%3],parameters=json.dumps(dict(season=2026,week=2+i%8))) for i in range(73)}
        first=self.payload()['selected']['history']
        self.assertEqual(len(first['runs']),50);self.assertTrue(first['has_older'])
        second=self.payload(history_before=first['runs'][-1]['run_id'])['selected']['history']
        self.assertEqual(len(second['runs']),23);self.assertFalse(second['has_older'])
        self.assertEqual({r['run_id'] for r in first['runs']+second['runs']},identifiers)
        legacy=self.seed(operation_id=None)
        self.assertNotIn(legacy,{r['run_id'] for r in self.payload()['selected']['history']['runs']})
        result=self.payload(include_legacy=True,run_id=legacy)['selected']
        self.assertIsNone(result['history']['runs'][0]['operation_id'])
        # Legacy history may be listed, but cannot populate an attributed detail.
        self.assertIsNone(result['run_detail'])

    def test_cross_selection_detail_and_attention_preserve_history(self):
        failed=self.seed(state='FAILED',verified=False)
        self.store.transition(failed,'FAILED','Fixture hold',error='Fixture failure')
        before=self.store.run(failed)
        self.assertIsNone(self.payload(2,run_id=failed)['selected']['run_detail'])
        self.assertTrue(self.payload()['selected']['attention'])
        for issue in self.store.problems():self.store.acknowledge(issue['id'])
        self.assertEqual(self.store.run(failed),before)
        result=self.payload(run_id=failed)['selected']
        # Acknowledgment does not resolve a durable failure/review hold.
        self.assertTrue(result['attention'])
        self.assertTrue(all(issue['requires_review'] for issue in result['attention']))
        self.assertEqual(result['run_detail']['view']['request_state'],'FAILED')


class BoardWidgetTests(BoardFixture):
    def open(self):
        root=tk.Tk();root.withdraw()
        app=Application(root,self.app,self.workflows,self.controller,self.store)
        app.open_operations_board()
        board=app.operations_board
        wait_for(root,lambda:len(board.rows)==14 and board.payload is not None)
        detail=board.open_details()
        wait_for(root,lambda:detail.payload is not None)
        self.assertNotIn("Activity unavailable",app.automation_copy.get())
        self.assertIn("Employee:",detail.summary.cget("text"))
        return root,app,detail

    def test_all14_selection_search_and_disabled_real_actions(self):
        root,app,detail=self.open();board=detail.board
        try:
            self.assertFalse(hasattr(board,'run_now'))
            self.assertFalse(hasattr(board,'tabs'))
            self.assertEqual(list(board.tree.get_children()),[op['id'] for op in self.operations])
            board.choose(self.operations[13]['id']);board.search.set('Abby');root.update()
            self.assertEqual(len(board.tree.get_children()),2)
            board.search.set('');root.update()
            self.assertEqual(len(board.tree.get_children()),14)
            with patch('mini_hq.operations_ui.messagebox.showerror'),patch.object(self.controller,'submit') as submit:
                for op in self.operations[1:]:
                    detail.choose(op['id']);self.assertIn('disabled',detail.run_now.state());detail.run_selected()
                submit.assert_not_called()
            detail.choose(self.operations[0]['id']);self.assertNotIn('disabled',detail.run_now.state())
        finally:app.close()

    def test_layout_geometry_normal_narrow_large_no_primary_horizontal_scroll(self):
        root,app,detail=self.open();board=detail.board;measurements=[]
        try:
            for width,height in [(1160,650),(720,620),(1680,900)]:
                board.window.geometry(f'{width}x{height}');root.update()
                self.assertEqual(tuple(board.tree.xview()),(0.,1.))
                self.assertEqual(root.tk.splitlist(board.tree.cget('columns')),board.columns)
                measurements.append(dict(size=[width,height],xview=list(board.tree.xview()),columns=[board.tree.column(k,'width') for k in board.columns]))
            out=ROOT/'runtime/operations_board_simple_table';out.mkdir(exist_ok=True)
            (out/'layout_geometry.json').write_text(json.dumps(measurements,indent=2)+'\n')
        finally:app.close()

    def test_sort_select_and_double_click_only_open_correct_details(self):
        from types import SimpleNamespace
        root,app,detail=self.open();board=detail.board
        try:
            before=self.store.rows('SELECT * FROM runs')
            with patch.object(self.controller,'submit') as submit:
                board.sort('process');board.sort('process');board.sort('number')
                self.assertEqual(list(board.tree.get_children()),[op['id'] for op in self.operations])
                target=self.operations[13]['id'];board.choose(target);root.update()
                box=board.tree.bbox(target)
                board.double_click(SimpleNamespace(y=box[1]+box[3]//2))
                wait_for(root,lambda:detail.payload and detail.payload['selected']['operation']['option']==14)
                self.assertEqual(detail.selected(),target)
                detail.show_advanced();self.assertIn('Unknown',json.dumps(detail.website.content))
                self.assertIn('Public deployment independently verified',json.dumps(detail.website.content))
                submit.assert_not_called()
            self.assertEqual(before,self.store.rows('SELECT * FROM runs'))
        finally:app.close()

    def test_background_reads_and_explicit_inspection_demo_submissions(self):
        root,app,board=self.open()
        try:
            original=self.store.rows;threads=[]
            def guarded(*a,**kw):
                self.assertIsNot(threading.current_thread(),threading.main_thread(),'Database query on Tk')
                threads.append(threading.current_thread().name);return original(*a,**kw)
            with patch.object(self.store,'rows',side_effect=guarded),patch.object(self.controller,'submit',return_value=123) as submit:
                board.choose(self.operations[1]['id']);board.inspect()
                wait_for(root,lambda:board.pending_submit is None)
                self.assertEqual(submit.call_args.args[:2],(self.operations[1]['id'],'read_only'))
                board.demo();wait_for(root,lambda:board.pending_submit is None)
                self.assertEqual(submit.call_args.args[:2],(self.operations[1]['id'],'demo'))
                board.choose(self.operations[3]['id'])
                wait_for(root,lambda:board.payload and board.payload['selected']['operation']['option']==4)
                self.assertTrue(threads)
        finally:app.close()

    def test_history_pages_and_shared_evidence_detail(self):
        for i in range(54):self.seed()
        root,app,board=self.open()
        try:
            self.assertEqual(len(board.history_tree.get_children()),50)
            iid=board.history_tree.get_children()[0];board.history_tree.selection_set(iid)
            wait_for(root,lambda:board.run_detail.content and 'execution_verified' in board.run_detail.content[2])
            self.assertIn('Not recorded',board.run_detail.content[0])
            board.history_page(True)
            wait_for(root,lambda:len(board.history_tree.get_children())==4)
            self.assertEqual(board.selected(),self.operations[0]['id'])
            board.history_page(False);wait_for(root,lambda:len(board.history_tree.get_children())==50)
        finally:app.close()

    def test_cancel_inflight_readiness_never_submits_or_confirms(self):
        root,app,board=self.open();release=threading.Event();started=threading.Event()
        def preview(parameters):
            self.assertIsNot(threading.current_thread(),threading.main_thread())
            started.set();release.wait(3)
            return dict(period=dict(season=2026,reporting_week=7,completed_game_week=6),rerun=False,expected_outputs=['fixture'])
        try:
            with patch.object(self.controller.weekly,'preview',side_effect=preview),patch.object(self.controller,'submit') as submit,patch('mini_hq.operations_ui.messagebox.askyesno') as confirm:
                board.run_selected();wait_for(root,started.is_set)
                board.cancel_preview();release.set();root.update()
                self.assertFalse(board.preview_pending);submit.assert_not_called();confirm.assert_not_called()
        finally:release.set();app.close()

    def test_close_board_cancels_its_pending_readiness_callback(self):
        root,app,board=self.open();release=threading.Event();started=threading.Event()
        def preview(parameters):
            started.set();release.wait(3)
            return dict(period=dict(season=2026,reporting_week=7,completed_game_week=6),rerun=False,expected_outputs=['fixture'])
        try:
            with patch.object(self.controller.weekly,'preview',side_effect=preview),patch.object(self.controller,'submit') as submit,patch('mini_hq.operations_ui.messagebox.askyesno') as confirm:
                board.run_selected();wait_for(root,started.is_set)
                self.assertTrue(board.after_ids)
                board.close();release.set();root.update()
                self.assertEqual(board.after_ids,set());submit.assert_not_called();confirm.assert_not_called()
        finally:release.set();app.close()


class SimpleTableProjectionTests(BoardFixture):
    def test_real_attempt_across_periods_and_later_failure_beats_old_verified(self):
        self.seed(parameters=json.dumps(dict(season=2025,week=4)))
        failed=self.seed(state='FAILED',verified=False,parameters=json.dumps(dict(season=2025,week=5)))
        self.seed(mode='read_only');self.seed(mode='demo')
        table=self.payload()['rows'][0]['table']
        self.assertEqual(table['last_sort'],self.store.run(failed)['started_at'])
        self.assertEqual(table['status'],'Failed');self.assertEqual(table['tag'],'failed')

    def test_queued_and_saved_authentication_never_fabricate_last_run(self):
        self.seed(mode='read_only');self.seed(mode='demo')
        self.seed(state='DISABLED',result=json.dumps(dict(skipped_authenticated=True,execution_state='skipped')))
        self.assertEqual(self.payload()['rows'][0]['table']['last_ran'],'No real run')
        self.seed(state='QUEUED')
        table=self.payload()['rows'][0]['table']
        self.assertEqual(table['last_ran'],'No real run');self.assertEqual(table['status'],'Queued')

    def test_deferred_source_check_is_history_not_actual_attempt(self):
        self.seed(state='QUEUED',started_at=NOW.isoformat(),result=json.dumps(dict(deferred=True)))
        self.assertEqual(self.payload()['rows'][0]['table']['last_ran'],'No real run')

    def test_strict_boolean_and_demo_never_verified(self):
        self.seed(result=json.dumps(dict(execution_verified=1,execution_state='completed')))
        self.seed(mode='demo');self.seed(mode='read_only')
        self.assertEqual(self.payload()['rows'][0]['table']['status'],'Unverified')
        self.seed()
        self.assertEqual(self.payload()['rows'][0]['table']['status'],'Verified')

    def test_effective_production_next_eligibility(self):
        self.store.set_setting('option1_automation_enabled',True)
        payload=self.payload()
        self.assertEqual(payload['rows'][0]['table']['next_sort'],payload['scheduler']['next_eligibility'])
        self.assertTrue(all(r['table']['next_run']=='Not scheduled' for r in payload['rows'][1:]))
        self.assertEqual(self.payload(observed=False)['rows'][0]['table']['next_run'],'Unconfirmed')
        self.observed.paused=True
        self.assertEqual(self.payload()['rows'][0]['table']['next_run'],'Not scheduled')
        self.observed.paused=False;self.store.set_setting('option1_automation_enabled',False)
        self.assertEqual(self.payload()['rows'][0]['table']['next_run'],'Disabled')
