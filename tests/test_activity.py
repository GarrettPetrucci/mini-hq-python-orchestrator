"""Stage 1 fixtures only: no producer execution, live scheduling or publication."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock,patch
from PIL import Image,ImageDraw

from mini_hq.config import ROOT,load_config,load_operations
from mini_hq.controller import Controller
from mini_hq.store import Store
from mini_hq.gui import Application,status_rows
from mini_hq.monitoring import (activity_snapshot,assigned_employee,run_details,run_presentation,
    scheduler_presentation,tv_model,verified_execution,progress_percent,operation_rows)
from mini_hq.activity_ui import detail_sections
from mini_hq.scene import RoomRenderer,fit_image,configured_box,hotspot_hit
from ui_helpers import wait_for

NOW=datetime(2026,10,23,18,tzinfo=timezone.utc)


class ActivityFixture(unittest.TestCase):
    def setUp(self):
        (ROOT/'tests/.tmp').mkdir(exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp')
        self.directory=Path(self.temp.name)
        self.app,self.workflows=load_config()
        self.app=deepcopy(self.app)
        self.app['source_project']=str(self.directory/'producer')
        calendar=Path(self.app['source_project'])/'weekly_injury_reports/data/report_calendar.json'
        calendar.parent.mkdir(parents=True)
        calendar.write_text(json.dumps({'2026':{'week_01_monday':'2026-09-07'}}))
        self.operations=load_operations()
        self.store=Store(self.directory/'state',self.workflows,self.operations)
        self.controller=Controller(self.store,self.app,self.workflows)
        self.observed=SimpleNamespace(thread=SimpleNamespace(is_alive=lambda:True),stop_event=threading.Event(),paused=False,draining=False)

    def tearDown(self):
        self.controller.shutdown();self.store.close();self.temp.cleanup()

    def seed(self,option=1,mode='real',state='SUCCESS',verified=True,**extra):
        op=self.operations[option-1]
        parameters=dict(season=2026,week=7,resolved_period=dict(reporting_week=7,completed_game_week=6))
        if option==2:parameters.pop('resolved_period')
        result=dict(execution_verified=verified,execution_state='completed') if state=='SUCCESS' else {}
        values=dict(workflow=op['department'],operation_id=op['id'],mode=mode,state=state,
            parameters=json.dumps(parameters),created_at=(NOW-timedelta(minutes=3)).isoformat(),
            updated_at=NOW.isoformat(),started_at=(NOW-timedelta(minutes=2)).isoformat() if state not in ('QUEUED','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED') else None,
            ended_at=NOW.isoformat() if state in ('SUCCESS','FAILED','DISABLED') else None,
            message='FIXTURE: authenticating publication',result=json.dumps(result),
            verification_state='verified' if verified else 'unknown',progress_kind='unknown',log_path=str(self.directory/'state/logs/fixture.jsonl'))
        values.update(extra)
        return self.store.execute('INSERT INTO runs('+','.join(values)+') VALUES('+','.join('?' for _ in values)+')',tuple(values.values()))

    def model(self,**kwargs):
        return tv_model(self.store,self.operations,app=self.app,controller=self.observed,now=NOW,**kwargs)


class PresentationTests(ActivityFixture):
    def test_running_is_separate_from_queued_waiting_and_approval(self):
        queued=self.seed(state='QUEUED')
        self.seed(option=2,state='WAITING_FOR_DEPENDENCY')
        self.seed(option=4,mode='demo',state='APPROVAL_REQUIRED')
        model=self.model()
        self.assertEqual(model['running_count'],0)
        self.assertEqual((model['queued_count'],model['waiting_count']),(1,2))
        self.assertTrue(all(not entry['indeterminate'] for entry in model['entries']))
        view=run_presentation(self.store.run(queued),self.operations,self.app,NOW,True)
        self.assertEqual(view['employee_activity'],'Not observed working')
        self.assertEqual(view['waiting_reason'],'FIXTURE: authenticating publication')

    def test_real_running_has_ids_actual_stage_elapsed_and_no_fake_percent(self):
        run=self.seed(state='RUNNING')
        self.seed(option=7,mode='demo',state='RUNNING')
        self.seed(option=1,mode='read_only',state='RUNNING')
        model=self.model();entry=model['entries'][0]
        self.assertEqual(model['running_count'],1)
        self.assertEqual((entry['run_id'],entry['option'],entry['actual_mode']),(run,1,'real'))
        self.assertEqual((entry['employee'],entry['elapsed_seconds']),('Abby',120))
        self.assertEqual(entry['employee_activity'],'Working')
        self.assertIn('authenticating',entry['stage'])
        self.assertIsNone(entry['percent']);self.assertTrue(entry['indeterminate'])

    def test_inspection_demo_and_unverified_completion_never_become_verified(self):
        for mode in ('demo','read_only'):
            self.seed(mode=mode)
        self.seed(verified=False)
        snapshot=activity_snapshot(self.store,self.operations,self.app,self.observed,NOW)
        self.assertEqual(snapshot['verified'],[])
        self.assertEqual(self.model()['entries'],[])
        self.assertIn('UNVERIFIED',snapshot['history'][0]['state'])

    def test_idle_ignores_acknowledged_historical_failure_and_later_inspection(self):
        success=self.seed()
        failed=self.seed(state='FAILED',verified=False)
        self.store.transition(failed,'FAILED','FIXTURE failure',error='fixture hold')
        for issue in self.store.problems():self.store.acknowledge(issue['id'])
        self.seed(mode='read_only',state='RUNNING')
        model=self.model()
        self.assertEqual(model['primary_run_id'],success)
        self.assertEqual(model['kind'],'idle')
        self.assertEqual(len(model['entries']),1)
        self.assertEqual(model['attention'],[])
        self.assertEqual(self.store.run(failed)['state'],'FAILED')

    def test_exact_single_and_multiple_critical_markers_override_success(self):
        self.seed();self.store.problem('FIXTURE critical hold')
        model=self.model()
        self.assertEqual(model['header'],'!!!!!! FIXTURE critical hold')
        self.assertEqual(model['kind'],'attention');self.assertFalse(model['animate'])
        self.store.problem('FIXTURE another hold')
        self.assertEqual(self.model()['header'],'!!!!!! MULTIPLE ERRORS')
        self.assertEqual(len(self.store.problems()),2)

    def test_missing_malformed_or_conflicting_verification_is_unknown(self):
        for result in (None,'{bad',json.dumps(dict(execution_verified=True)),json.dumps(dict(execution_verified=False,execution_state='completed'))):
            run=self.seed(result=result)
            self.assertFalse(verified_execution(self.store.run(run)))
        self.assertEqual(self.model()['entries'],[])
        rows=operation_rows(self.store,self.operations,dict(season=2026,week=7),'real')
        self.assertEqual(rows[0]['last_verified_execution'],'Unknown')

    def test_json_true_survives_sqlite_integer_extraction_without_accepting_numeric_one(self):
        accepted=self.seed()
        raw=self.store.run(accepted)['result']
        extracted=self.store.rows("SELECT json_extract(result,'$.execution_verified') AS flag,json_type(result,'$.execution_verified') AS kind FROM runs WHERE id=?",(accepted,))[0]
        self.assertEqual(extracted,dict(flag=1,kind='true'))
        self.assertIs(json.loads(raw)['execution_verified'],True)
        for value in (1,1.0,'true','1',False,None,{},[]):
            run=self.seed(result=json.dumps(dict(execution_verified=value,execution_state='completed')),
                          ended_at=(NOW+timedelta(seconds=10)).isoformat())
            self.assertFalse(verified_execution(self.store.run(run)),repr(value))
        for mode in ('read_only','demo'):
            self.seed(mode=mode)
        snapshot=activity_snapshot(self.store,self.operations,self.app,self.observed,NOW)
        self.assertEqual([view['run_id'] for view in snapshot['verified']],[accepted])
        self.assertEqual(self.model()['primary_run_id'],accepted)
        row=operation_rows(self.store,self.operations,dict(season=2026,week=7),'real')[0]
        self.assertEqual(row['last_verified_execution'],NOW.isoformat())
        self.assertEqual(self.store.run(accepted)['result'],raw)

    def test_report_week_completed_week_freshness_and_execution_clock_separate(self):
        run=self.seed()
        evidence=dict(verified=True,event_week=6,execution_verified=False,publications=[dict(authenticated=True,published_at=(NOW-timedelta(hours=5)).isoformat())])
        self.store.execute('INSERT INTO reconciliation VALUES(?,?,?,?)',('refresh_weekly_data','2026:7',json.dumps(evidence),NOW.isoformat()))
        detail=run_details(self.store,run,self.operations,self.app,NOW)
        self.assertEqual((detail['view']['reporting_week'],detail['view']['completed_game_week']),(7,6))
        self.assertIn('5.0h old',detail['summary']['freshness'])
        self.assertEqual(detail['summary']['last_verified_execution'],NOW.isoformat())
        self.assertEqual(detail['summary']['evidence_checked_at'],NOW.isoformat())
        text=detail_sections(detail,scheduler_presentation(self.store,self.app,self.observed,NOW))[0]
        self.assertIn('reporting Week 7 · completed game Week 6',text)
        self.assertIn('Publication age',text)

    def test_saved_publication_alone_is_never_new_execution(self):
        self.store.execute('INSERT INTO reconciliation VALUES(?,?,?,?)',('refresh_weekly_data','2026:7',json.dumps(dict(verified=True,event_week=6)),NOW.isoformat()))
        self.assertEqual(self.model()['entries'],[])
        self.assertEqual(self.store.rows('SELECT * FROM runs'),[])

    def test_effective_eligibility_requires_observed_owner_enabled_calendar_and_gate(self):
        self.store.set_setting('option1_automation_enabled',True)
        state=scheduler_presentation(self.store,self.app,self.observed,NOW)
        self.assertEqual(state['next_eligibility'],'2026-10-27T09:00:00-04:00')
        self.assertIn('source validation required; execution not guaranteed',state['next_label'])
        self.assertIn('startup catch-up enabled',state['summary'])
        unknown=scheduler_presentation(self.store,self.app,None,NOW)
        self.assertIsNone(unknown['next_eligibility']);self.assertFalse(unknown['observed'])
        self.observed.paused=True
        self.assertIsNone(scheduler_presentation(self.store,self.app,self.observed,NOW)['next_eligibility'])
        self.observed.paused=False
        self.app['source_project']=str(self.directory/'missing')
        self.assertIsNone(scheduler_presentation(self.store,self.app,self.observed,NOW)['next_eligibility'])

    def test_abby_current_assignment_does_not_attribute_historical_worker(self):
        run=self.seed()
        before=self.store.run(run)
        view=run_presentation(before,self.operations,self.app,NOW,True)
        self.assertEqual(view['employee'],'Abby');self.assertEqual(view['recorded_worker'],'Not recorded')
        self.assertEqual(view['employee_activity'],'Not observed working')
        self.assertEqual(assigned_employee(self.operations[1],self.app),'Abby')
        self.assertEqual(assigned_employee(self.operations[2],self.app),'Injury Reports employee')
        self.assertEqual(self.store.run(run),before)

    def test_historical_scope_stays_season_wide_for_profiles(self):
        run=self.seed(option=2)
        view=run_presentation(self.store.run(run),self.operations,self.app,NOW)
        self.assertIn('season-wide master',view['period'])
        self.assertIsNone(view['completed_game_week'])

    def test_calendar_context_does_not_relabel_report_or_master_operations_as_completed(self):
        for option in (2,12):
            operation=self.operations[option-1]
            run=self.controller.submit(operation['id'],'read_only',dict(season=2026,week=7))
            view=run_presentation(self.store.run(run),self.operations,self.app,NOW)
            self.assertIsNone(view['completed_game_week'])
            self.assertNotIn('completed game',view['period'])
            self.assertEqual(view['execution_week'],None if option==2 else 7)

    def test_progress_only_uses_real_measurement_contract(self):
        run=self.store.run(self.seed(state='RUNNING'))
        self.assertIsNone(progress_percent(dict(run,progress=90)))
        self.assertIsNone(progress_percent(dict(run,progress_kind='simulated',completed_units=3,total_units=4)))
        self.assertEqual(progress_percent(dict(run,progress_kind='measured',completed_units=3,total_units=4)),75)
        self.assertIsNone(progress_percent(dict(run,progress_kind='measured',completed_units=5,total_units=4)))

    def test_history_is_bounded_without_losing_old_pending_requests(self):
        queued=self.seed(state='QUEUED')
        for _ in range(85):self.seed(option=2)
        snapshot=activity_snapshot(self.store,self.operations,self.app,self.observed,NOW)
        self.assertEqual(len(snapshot['history']),80)
        self.assertEqual(snapshot['active'][0]['run_id'],queued)
        self.assertTrue(snapshot['history_has_older'])
        older=activity_snapshot(self.store,self.operations,self.app,self.observed,NOW,snapshot['history'][-1]['run_id'])
        self.assertEqual(len(older['history']),6)
        self.assertFalse(older['history_has_older'])
        self.assertEqual(len({run['run_id'] for run in snapshot['history']+older['history']}),86)

    def test_legacy_real_weekly_status_is_not_disabled(self):
        self.seed()
        rows={row[0]:row for row in status_rows(self.store,self.workflows,'real',self.operations)}
        self.assertEqual(rows['weekly_data'][2],'VERIFIED SUCCESS')
        self.assertEqual(rows['consensus_rankings'][2],'DISABLED')

    def test_geometry_scaling_preserves_hit_regions_and_original_art(self):
        before=hashlib.sha256((ROOT/self.app['background']).read_bytes()).hexdigest()
        self.seed(state='RUNNING');model=self.model();renderer=RoomRenderer(ROOT,self.app)
        for size in ((480,265),(600,315),(1200,665),(1700,1000)):
            first=renderer.render(size,model,animation_frame=0)
            second=renderer.render(size,model,animation_frame=5)
            self.assertNotEqual(first.tobytes(),second.tobytes())
            fit=fit_image(renderer.original.size,size)
            for key in ('tv_screen','postit_board'):
                box=configured_box(self.app,key,(fit.width,fit.height))
                self.assertTrue(hotspot_hit(self.app,key,renderer.original.size,size,fit.x+(box[0]+box[2])/2,fit.y+(box[1]+box[3])/2))
            self.assertEqual(first.getpixel((fit.x+10,fit.y+10)),renderer.original.resize((fit.width,fit.height),Image.Resampling.NEAREST).getpixel((10,10)))
        self.assertEqual(hashlib.sha256((ROOT/self.app['background']).read_bytes()).hexdigest(),before)

    def test_small_critical_marker_renders_all_error_words_without_ellipsis(self):
        self.store.problem('Fixture first');self.store.problem('Fixture second')
        renderer=RoomRenderer(ROOT,self.app)
        original=ImageDraw.ImageDraw.text
        for size in ((480,265),(600,315)):
            with patch.object(ImageDraw.ImageDraw,'text',autospec=True,side_effect=original) as drawing:
                renderer.render(size,self.model())
            words=[call.args[2] for call in drawing.call_args_list]
            self.assertIn('!!!!!!',words)
            self.assertTrue('MULTIPLE ERRORS' in words or ('MULTIPLE' in words and 'ERRORS' in words))


class ActivityGuiTests(ActivityFixture):
    def make_gui(self):
        root=tk.Tk();app=Application(root,self.app,self.workflows,self.controller,self.store)
        return root,app

    def test_tv_opens_activity_without_details_and_keeps_explicit_details_and_legacy_access(self):
        run=self.seed()
        root,app=self.make_gui()
        try:
            wait_for(root,lambda:app.presentation is not None)
            fit=fit_image(app.renderer.original.size,(app.canvas.winfo_width(),app.canvas.winfo_height()))
            box=configured_box(self.app,'tv_screen',(fit.width,fit.height))
            app.canvas.event_generate('<Button-1>',x=round(fit.x+(box[0]+box[2])/2),y=round(fit.y+(box[1]+box[3])/2))
            wait_for(root,lambda:app.activity_center is not None and app.activity_center.selected_run==run)
            self.assertIsNone(app.activity_center.detail)
            app.activity_center.open_details()
            wait_for(root,lambda:app.activity_center.detail.content and 'Recorded worker' in app.activity_center.detail.content[0])
            self.assertEqual(app.activity_center.selected_run,run)
            self.assertIsNone(app.dashboard)
            self.assertIn('completed game Week 6',app.activity_center.detail.content[0])
            with patch.object(self.store,'rows',side_effect=AssertionError('TV render must not read SQLite')):
                app.render(force=True)
            app.open_dashboard('real');root.update()
            wait_for(root,lambda:app.worker_tree.exists('weekly_data'))
            self.assertEqual(app.worker_tree.item('weekly_data','values')[1],'VERIFIED SUCCESS')
            self.assertNotIn('unattended production disabled',app.schedule_text.get('1.0','end').lower())
        finally:app.close()

    def test_explicit_attention_acknowledgment_preserves_failed_outcome(self):
        run=self.seed(state='FAILED',verified=False)
        self.store.transition(run,'FAILED','FIXTURE failed',error='FIXTURE source hold')
        root,app=self.make_gui()
        try:
            app.open_activity(attention=True)
            center=app.activity_center
            wait_for(root,lambda:center.selected_issue is not None)
            self.assertIsNone(center.detail)
            center.select_attention(open_details=True)
            self.assertEqual(len(self.store.problems()),1)
            center.acknowledge.invoke()
            wait_for(root,lambda:len(app.presentation['attention'])==0)
            self.assertEqual(self.store.run(run)['state'],'FAILED')
            self.assertTrue(self.store.rows('SELECT acknowledged_at FROM attention')[0]['acknowledged_at'])
        finally:app.close()

    def test_unlinked_attention_retains_issue_timestamp_and_explicit_ack_action(self):
        self.store.problem('FIXTURE controller issue')
        root,app=self.make_gui()
        try:
            app.open_activity(attention=True)
            center=app.activity_center
            wait_for(root,lambda:center.selected_issue is not None)
            self.assertIsNone(center.detail)
            center.select_attention(open_details=True)
            self.assertIn('Created:',center.detail.content[0])
            self.assertIn('No run is linked',center.detail.content[0])
            self.assertNotIn('disabled',center.acknowledge.state())
            self.assertEqual(len(self.store.problems()),1)
        finally:app.close()

    def test_board_keeps_all_rows_and_uses_same_assignment_and_effective_copy(self):
        root,app=self.make_gui()
        try:
            app.open_operations_board();board=app.operations_board
            wait_for(root,lambda:len(board.rows)==14)
            self.assertEqual(board.rows['refresh_weekly_data']['employee'],'Abby')
            self.assertEqual(board.rows['refresh_player_profiles']['employee'],'Abby')
            self.assertIn('controller health unobserved',app.automation_copy.get().lower())
            self.assertEqual(len(board.tree.get_children()),14)
        finally:app.close()

    def test_activity_center_tables_fit_narrow_and_normal_without_callback_errors(self):
        self.seed()
        root,app=self.make_gui()
        try:
            app.open_activity();center=app.activity_center
            wait_for(root,lambda:bool(center.items))
            errors=[];root.report_callback_exception=lambda *args:errors.append(args)
            for width,height in [(680,600),(1200,780)]:
                center.window.geometry(f'{width}x{height}');root.update()
                self.assertIsNone(center.detail)
                self.assertEqual(tuple(center.tree.xview()),(0.,1.))
                self.assertEqual(tuple(center.active_tree.xview()),(0.,1.))
                self.assertLessEqual(center.footer.winfo_rooty()+center.footer.winfo_height(),center.window.winfo_rooty()+center.window.winfo_height())
            self.assertEqual(errors,[])
        finally:app.close()

    def test_overview_has_styled_sections_and_status_without_removing_raw_evidence(self):
        run=self.seed()
        root,app=self.make_gui()
        try:
            app.open_activity();center=app.activity_center
            wait_for(root,lambda:center.selected_run is not None)
            center.open_details()
            wait_for(root,lambda:center.detail.content and 'VERIFICATION' in center.detail.content[0])
            self.assertEqual(len(center.detail.texts[0].tag_ranges('section')),12)
            self.assertIn('VERIFIED SUCCESS',center.detail.status.cget('text'))
            self.assertEqual(str(center.detail.status.cget('foreground')),'#89e0c2')
            self.assertIn('execution_verified',center.detail.content[2])
            self.assertEqual([center.detail.tabs.tab(i,'text') for i in range(3)],['Overview','Events / log','Evidence'])
            detail=run_details(self.store,run,self.operations,self.app,NOW)
            detail['view']['actual_mode']='read_only';detail['view']['mode']='SCAN';detail['view']['verified']=False;detail['view']['state']='INSPECTION COMPLETE'
            center.detail.show(detail,app.presentation['scheduler'])
            self.assertNotEqual(str(center.detail.status.cget('foreground')),'#89e0c2')
        finally:app.close()

    def test_history_retains_all_modes_active_requests_and_bounded_paging(self):
        active=self.seed(state='RUNNING')
        for _ in range(82):self.seed(option=2)
        root,app=self.make_gui()
        try:
            app.open_activity();center=app.activity_center
            wait_for(root,lambda:bool(center.items))
            self.assertTrue(center.active_tree.exists(str(active)))
            self.assertEqual(len(center.tree.get_children()),80)
            center.history_page(True)
            wait_for(root,lambda:app.presentation.get('history_before')==center.history_before and len(center.tree.get_children())==3)
            self.assertTrue(center.tree.exists(str(active)))
            center.history_page(False)
            wait_for(root,lambda:app.presentation.get('history_before') is None and len(center.tree.get_children())==80)
        finally:app.close()

    def test_narrow_actionable_attention_keeps_footer_visible_and_hides_it_after_selection(self):
        self.store.problem('FIXTURE issue')
        run=self.seed()
        root,app=self.make_gui()
        try:
            app.open_activity(attention=True);center=app.activity_center
            wait_for(root,lambda:center.selected_issue is not None)
            self.assertIsNone(center.detail)
            center.select_attention(open_details=True)
            center.window.geometry('680x600');root.update()
            self.assertTrue(center.acknowledge.winfo_ismapped())
            self.assertLessEqual(center.footnote.winfo_rooty()+center.footnote.winfo_height(),center.issue_window.winfo_rooty()+center.issue_window.winfo_height())
            center.select_run(run)
            # select_run may choose the linked issue first only when it has this ID;
            # this fixture's controller issue deliberately has no linked run.
            root.update()
            self.assertIn('disabled',center.acknowledge.state())
            self.assertEqual(len(self.store.problems()),1)
        finally:app.close()
