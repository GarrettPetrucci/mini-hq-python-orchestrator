"""Coordinated acceptance using copied producer dispatch, disposable DBs and native Tk."""
from contextlib import redirect_stdout
from datetime import datetime,timedelta,timezone
import io,json,time
from types import SimpleNamespace
from unittest.mock import Mock,patch
import tkinter as tk
from test_full_pipeline_reuse import PipelineTests
from test_full_pipeline_live_progress import LivePipelineTests,VISUALS
from test_manual_popup_period import PopupPeriodPathTests
from test_operations_board import BoardFixture
from mini_hq import operation_runner as runner,data_policy as policy
from mini_hq.board_runtime import RuntimeHistoryCache,runtime_cells
from mini_hq.department_catalog import display_number
from mini_hq.department_catalog import manual_visual_operation
from mini_hq.operations_ui import OperationsBoard
from mini_hq.gui import Application
from ui_helpers import wait_for

class DispatchAcceptance(PipelineTests):
    def test_each_individual_request_is_exact_and_2001_ignores_broken_3002(self):
        self.fail={'3002'}
        for number in ('2001','2002','2003','2004','2005'):
            self.calls.clear();self.entry_calls.clear()
            with redirect_stdout(io.StringIO()):
                self.assertTrue(runner.dispatch(self.directory,number,2026,9,
                    'SATURDAY' if number in ('2004','2005') else None))
            self.assertEqual(self.calls,[(number,2026,9)])
            self.assertIs(self.entry_calls[0][3]['include_visual_followups'],False)

    def test_startup_due_operations_dispatch_independently_and_no_2005_is_created(self):
        from pathlib import Path
        self.now=datetime(2026,11,8,2,tzinfo=timezone.utc)
        for identifier in policy.SUPPORTED:
            self.controller.operations[identifier]['production_enabled']=True
            self.store.set_setting(policy.setting(identifier),True)
        def due(identifier,app,now):
            return [dict(season=2026,week=9,phase='SATURDAY' if identifier==policy.INTAKE else None,
                occurrence=(now-timedelta(minutes=1)).isoformat(),deadline=(now+timedelta(hours=1)).isoformat())]
        with patch.object(policy,'occurrences',side_effect=due):
            self.controller.operation_scheduling_tick(self.now)
        rows=self.store.rows('SELECT * FROM runs ORDER BY id')
        self.assertEqual([display_number(self.controller.operations[r['operation_id']]) for r in rows],['2001','2002','2003','2004'])
        for run in rows:
            self.calls.clear();params=json.loads(run['parameters'])
            self.controller._advance_operation(run,params)
            self.controller.production_jobs[run['id']].result(timeout=5)
            self.controller._advance_operation(self.store.run(run['id']),params)
            self.assertEqual(self.calls,[(display_number(self.controller.operations[run['operation_id']]),2026,9)])
            self.assertEqual(self.store.run(run['id'])['state'],'SUCCESS')
        self.controller.operation_scheduling_tick(self.now)
        self.assertEqual(self.data_rows('2005'),[])

class WeekAcceptance(BoardFixture):
    now=datetime(2026,11,3,21,tzinfo=timezone.utc)
    def saved(self,option,week,seconds,state='SUCCESS'):
        return self.seed(option=option,state=state,verified=False,
            parameters=json.dumps(dict(season=2026,week=week)),
            created_at=self.now.isoformat(),started_at=(self.now-timedelta(seconds=seconds)).isoformat(),
            ended_at=self.now.isoformat(),result=json.dumps(dict(launcher='subprocess',exit_code=0 if state=='SUCCESS' else 1,
                execution_state='completed' if state=='SUCCESS' else 'failed',execution=dict(elapsed_seconds=seconds),
                error='week '+str(week)+' fixture failure' if state=='FAILED' else None)))
    def view(self,week,option=1,**fields):
        return self.payload(option,now=self.now,parameters=dict(season=2026,week=week),**fields)

    def test_all_data_fields_history_details_counts_and_cache_follow_recorded_week(self):
        cache=RuntimeHistoryCache()
        for option in (1,2,3,4,11):
            with self.subTest(option=option):
                previous=self.saved(option,9,11);latest=self.saved(option,9,22)
                historical=self.saved(option,8,33,'FAILED')
                nine=self.view(9,option)['selected'];eight=self.view(8,option)['selected']
                self.assertEqual(nine['row']['latest_execution']['id'],latest)
                self.assertEqual(nine['row']['table']['run_time_seconds'],22)
                self.assertEqual(nine['row']['table']['previous_run_time_seconds'],11)
                self.assertEqual(nine['row']['run_count'],2)
                self.assertEqual([r['run_id'] for r in nine['history']['runs']],[latest,previous])
                self.assertEqual(eight['row']['table']['run_time_seconds'],33)
                self.assertIsNone(eight['row']['table']['previous_run_time_seconds'])
                self.assertEqual(eight['row']['run_count'],1)
                self.assertEqual(eight['run_detail']['run']['id'],historical)
                self.assertIn('Failed',eight['row']['table']['status'])
                self.assertIn('Reporting Week 8',eight['row']['table']['last_ran'])
                self.assertIsNone(self.view(9,option,run_id=historical)['selected']['run_detail'])
                empty=self.view(7,option)['selected']
                self.assertEqual(empty['row']['run_count'],0);self.assertEqual(empty['history']['runs'],[])
                self.assertIsNone(empty['row']['table']['run_time_seconds'])
                for week,expected in ((8,33),(9,22),(8,33)):
                    values=cache.read(self.store,[self.operations[option-1]['id']],0,self.now,True,dict(season=2026,week=week))
                    self.assertEqual(values[self.operations[option-1]['id']]['run_time_seconds'],expected)

    def test_current_next_runs_only_independent_schedules_and_filter_never_changes_settings(self):
        for identifier in policy.SUPPORTED:
            self.controller.operations[identifier]['production_enabled']=True
            next(op for op in self.operations if op['id']==identifier)['production_enabled']=True
            self.store.set_setting(policy.setting(identifier),True)
        before={t:self.store.rows('SELECT * FROM '+t) for t in ('background_settings','operation_schedules','schedules')}
        for week in (8,10):
            self.assertTrue(all(row['table']['next_run']=='—' for row in self.view(week)['rows']))
        rows={r['operation_id']:r for r in self.view(9)['rows']}
        for identifier in policy.SUPPORTED[:-1]:
            self.assertTrue(rows[identifier]['table']['next_sort'],identifier)
        for identifier in (policy.STORIES,*VISUALS.values()):
            self.assertEqual(rows[identifier]['table']['next_run'],'Not scheduled')
        self.assertEqual(before,{t:self.store.rows('SELECT * FROM '+t) for t in before})

    def test_all_visual_history_latest_previous_and_details_are_scoped_to_request_week(self):
        for number,identifier in VISUALS.items():
            op=manual_visual_operation(self.operations,identifier)
            ids=[]
            for week,seconds in ((9,11),(9,22),(8,33)):
                run_id=self.store.enqueue_operation(op,dict(season=2026,week=week,manual_run=True,
                    visual_mode='visual',visual_number=number),'fixture:'+number+':'+str(seconds),'manual')
                self.store.execute('UPDATE runs SET state=?,started_at=?,ended_at=?,result=? WHERE id=?',
                    ('SUCCESS',(self.now-timedelta(seconds=seconds)).isoformat(),self.now.isoformat(),
                     json.dumps(dict(launcher='subprocess',exit_code=0,execution_state='completed',execution=dict(elapsed_seconds=seconds))),run_id))
                ids.append(run_id)
            nine=self.view(9,operation_id=identifier)['selected']
            eight=self.view(8,operation_id=identifier)['selected']
            self.assertEqual([r['run_id'] for r in nine['history']['runs']],list(reversed(ids[:2])))
            self.assertEqual((nine['row']['table']['run_time_seconds'],nine['row']['table']['previous_run_time_seconds']),(22,11))
            self.assertEqual(nine['row']['run_count'],2)
            self.assertEqual(eight['row']['table']['run_time_seconds'],33)
            self.assertIsNone(eight['row']['table']['previous_run_time_seconds'])
            self.assertEqual(eight['run_detail']['run']['id'],ids[-1])
            self.assertIsNone(self.view(9,operation_id=identifier,run_id=ids[-1])['selected']['run_detail'])
            self.assertEqual([r['run_id'] for r in self.view(8,operation_id=identifier)['selected']['history']['runs']],[ids[-1]])
        self.assertEqual(len(self.store.rows('SELECT * FROM runs')),12)

    def test_native_week_switch_clears_stale_advanced_history_errors_and_returns_records(self):
        old=self.saved(1,8,33,'FAILED');current=self.saved(1,9,22)
        root=tk.Tk();root.withdraw();Application._style(SimpleNamespace(root=root))
        app=SimpleNamespace(root=root,controller=self.controller,app=dict(self.app,season=2026,week=9),request_presentation=Mock())
        board=OperationsBoard(app)
        try:
            board.manual_week.set('2026 Week 8');board.choose(self.operations[0]['id']);detail=board.open_details()
            board.apply_snapshot(self.view(8));root.update()
            detail.selected_run=old;detail.history_before=old;detail.history_back=[None]
            self.assertEqual(detail.history_tree.get_children(),(str(old),))
            board.manual_week.set('2026 Week 9')
            self.assertIsNone(detail.selected_run);self.assertIsNone(detail.history_before)
            self.assertEqual(detail.history_back,[]);self.assertEqual(detail.history_tree.get_children(),())
            self.assertIsNone(detail.payload);self.assertEqual(detail.summary.cget('text'),'')
            board.apply_snapshot(self.view(8));self.assertIsNone(board.payload)
            board.apply_snapshot(self.view(9));self.assertEqual(detail.history_tree.get_children(),(str(current),))
            board.manual_week.set('2026 Week 8');board.apply_snapshot(self.view(8))
            self.assertEqual(detail.history_tree.get_children(),(str(old),))
            self.assertEqual(board.request_state()['parameters']['week'],8)
        finally:board.close();root.update_idletasks();root.destroy()

class IndividualUIAcceptance(PopupPeriodPathTests):
    def test_individual_2001_week8_run_button_reaches_actual_ffp_game7_only(self):
        self.board.manual_week.set('2026 Week 8')
        with patch('mini_hq.operations_ui.messagebox.askyesno',return_value=True):
            self.board.run_operation('refresh_weekly_data')
            wait_for(self.root,lambda:self.board.pending_submit is None and bool(self.store.rows('SELECT id FROM runs')))
        run=self.store.rows('SELECT * FROM runs ORDER BY id DESC')[0];params=json.loads(run['parameters'])
        self.controller._advance_operation(run,params)
        self.controller.production_jobs[run['id']].result(timeout=5)
        self.controller._advance_operation(self.store.run(run['id']),params)
        self.assertEqual(self.executed,[('2001',2026,8)])
        self.refresh.assert_called_once_with(2026,7,project=__import__('pathlib').Path(self.app['source_project']))
        self.assertEqual(self.store.run(run['id'])['state'],'SUCCESS')

class RuntimeAcceptance(LivePipelineTests):
    def test_all_visual_modes_run_immediately_tick_without_output_and_keep_completed_durations_by_week(self):
        for number in VISUALS:
            for mode in ('full','visual'):
                with self.subTest(number=number,mode=mode):
                    self.stdout=type(self.stdout)();self.closed=__import__('threading').Event()
                    self.process.stdout=self.stdout;self.process.stderr=io.BytesIO();self.process.wait=self.wait_process
                    self.start(number,mode)
                    start=self.row(number)['table']['run_time_seconds']
                    self.assertIn('Running',self.row(number)['table']['status'])
                    self.assertTrue(self.row(number)['table']['runtime_live'])
                    self.now+=timedelta(seconds=5)
                    self.assertEqual(self.row(number)['table']['run_time_seconds'],start+5)
                    self.assertEqual(runtime_cells(self.row(number)['table'],1)[0],runtime_cells(dict(run_time_seconds=start+6))[0])
                    empty=self.payload(now=self.now,parameters=dict(season=2026,week=8))
                    other=next(r for r in empty['rows'] if r['operation_id']==VISUALS[number])
                    self.assertIsNone(other['current']);self.assertIsNone(other['table']['run_time_seconds'])
                    self.emit(number,'RUNNING','Selected visual stage')
                    self.assertIn('Selected visual stage',self.row(number)['current']['stage'])
                    self.emit(number,'FAILED' if mode=='visual' else 'OK')
                    self.finish(1 if mode=='visual' else 0)
                    row=self.row(number);result=json.loads(self.store.run(self.run_id)['result'])
                    self.assertEqual(row['table']['run_time_seconds'],result['execution']['elapsed_seconds'])
                    self.assertEqual(row['table']['status'],'Failed' if mode=='visual' else 'Completed')
                    self.assertFalse(row['table']['runtime_live'])
                    self.assertEqual(row['run_count'],2 if mode=='visual' else 1)
                    if mode=='visual':self.assertIsNotNone(row['table']['previous_run_time_seconds'])
                    self.assertEqual(self.events()[-1]['number'],number)
                    self.states={}
