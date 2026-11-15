"""Phase 3B fixtures only. No producer network calls or production writes."""
from concurrent.futures import Future
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import csv
import json
from pathlib import Path
import tempfile
import time
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from mini_hq.config import ROOT, load_config, load_operations
from mini_hq.controller import Controller
from mini_hq.store import Store
from mini_hq.periods import resolve, next_tuesday, weekly_slot
from mini_hq.scheduling import weekly_plan, POLICIES
from mini_hq.weekly import WeeklyAdapter, OPTION, UNATTENDED_ENABLED
from mini_hq.weekly_bridge import no_pending_writes, verify_completion, run, source_availability, retry_safe_failure
from mini_hq.monitoring import operation_rows, tv_model, progress_percent

CALENDAR={'2026':{'week_01_monday':'2026-09-07'},'2027':{'week_01_monday':'2027-09-06'}}
NOW=datetime(2026,10,27,14,tzinfo=timezone.utc)
OP=dict(period_semantics='completed')


class PeriodTests(unittest.TestCase):
    def period(self, week, **kwargs):
        return resolve(OP,dict(season=2026,week=week),calendar=CALENDAR,now=NOW,**kwargs)

    def test_week_7_and_8_are_completed_6_and_7(self):
        self.assertEqual(self.period(7)['completed_game_week'],6)
        self.assertEqual(self.period(8)['execution_week'],7)

    def test_week_one_is_blocked_and_other_operations_keep_semantics(self):
        self.assertFalse(self.period(1)['eligible'])
        self.assertEqual(resolve(dict(period_semantics='reporting'),dict(season=2026,week=7))['execution_week'],7)
        self.assertIsNone(resolve(dict(period_semantics='season'),dict(season=2026,week=7))['execution_week'])
        self.assertEqual(resolve(dict(period_semantics='completed_legacy'),dict(season=2026,week=1))['execution_week'],1)

    def test_automatic_rollover_does_not_use_settings(self):
        a=resolve(OP,dict(season=2001,week=2),calendar=CALENDAR,now=NOW,selection='automatic')
        b=resolve(OP,{},calendar=CALENDAR,now=NOW+timedelta(days=7),selection='automatic')
        self.assertEqual((a['season'],a['reporting_week'],b['reporting_week']),(2026,8,9))
        self.assertEqual(a['selection'],'automatic')

    def test_manual_historical_period_is_preserved(self):
        p=self.period(3)
        self.assertEqual((p['reporting_week'],p['execution_week'],p['selection']),(3,2,'manual'))

    def test_tuesday_gate_and_dst(self):
        slot=weekly_slot(CALENDAR,2026,7)
        self.assertEqual((slot.weekday(),slot.hour),(1,9))
        for now, expected in ((slot-timedelta(seconds=1),False),(slot,True)):
            p=resolve(OP,dict(season=2026,week=7),calendar=CALENDAR,now=now)
            self.assertEqual(p['eligible'],expected)
        self.assertEqual(next_tuesday(datetime(2026,10,30,tzinfo=timezone.utc)).astimezone(timezone.utc).hour,14)
        self.assertEqual(next_tuesday(datetime(2026,10,20,12,tzinfo=timezone.utc)).astimezone(timezone.utc).hour,13)

    def test_january_retains_nfl_season_and_end_boundary_blocks(self):
        p=resolve(OP,{},calendar=CALENDAR,now=datetime(2027,1,5,15,tzinfo=timezone.utc),selection='automatic')
        self.assertEqual((p['season'],p['reporting_week'],p['completed_game_week']),(2026,18,17))
        with self.assertRaisesRegex(ValueError,'Week 19'):
            resolve(OP,{},calendar=CALENDAR,now=datetime(2027,1,12,15,tzinfo=timezone.utc),selection='automatic')
        p=resolve(OP,{},calendar=CALENDAR,now=datetime(2027,9,14,15,tzinfo=timezone.utc),selection='automatic')
        self.assertEqual((p['season'],p['completed_game_week']),(2027,1))

    def test_invalid_calendar_and_future_manual_period_block(self):
        self.assertFalse(self.period(9)['eligible'])
        with self.assertRaises(ValueError):
            resolve(OP,dict(season=2025,week=7),calendar=CALENDAR,now=NOW)
        with self.assertRaises(ValueError):
            resolve(OP,{},calendar=CALENDAR,now=datetime(2026,10,1),selection='automatic')


class WeeklyFixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp')
        self.root=Path(self.temp.name)
        self.app,self.workflows=load_config()
        self.app=dict(self.app,source_project=str(self.root/'producer'),season=2000,week=1)
        calendar=self.root/'producer/weekly_injury_reports/data/report_calendar.json'
        calendar.parent.mkdir(parents=True)
        calendar.write_text(json.dumps(CALENDAR))
        interpreter=self.root/'producer/venv/Scripts/python.exe'
        interpreter.parent.mkdir(parents=True);interpreter.touch()
        self.app['source_interpreter']=str(interpreter)
        self.store=Store(self.root/'state',self.workflows)
        self.controller=Controller(self.store,self.app,self.workflows,preserve_pending=True,demo_step_seconds=0)
        self.params=dict(season=2026,week=6,production_confirmed=True)

    def tearDown(self):
        self.controller.shutdown();self.store.close();self.temp.cleanup()

    def submit(self):
        return self.controller.submit(OPTION,'real',self.params)

    def finish(self, result):
        def execution(parameters, progress):
            progress('Fixture producer stage',dict(kind='stage',message='fixture'))
            return result
        with patch.object(self.controller.weekly,'execute',side_effect=execution):
            job=self.submit()
            for _ in range(100):
                self.controller.tick()
                if self.store.run(job)['state'] in ('SUCCESS','FAILED'):
                    break
                time.sleep(.002)
        return self.store.run(job)

    def test_manual_confirmation_and_other_production_locks(self):
        with self.assertRaises(PermissionError):
            self.controller.submit(OPTION,'real',dict(season=2026,week=6))
        for operation in load_operations()[1:]:
            with self.assertRaises(PermissionError):
                self.controller.submit(operation['id'],'real',self.params)
        with self.assertRaises(PermissionError):
            self.controller.submit(OPTION,'real',self.params,trigger='catch_up')

    def test_duplicate_requests_preserve_resolved_history(self):
        job=self.submit()
        self.assertEqual(job,self.submit())
        with self.assertRaises(ValueError):
            self.controller.submit(OPTION,'real',dict(self.params,week=5))
        run=self.store.run(job)
        p=json.loads(run['parameters'])['resolved_period']
        self.assertEqual((p['season'],p['reporting_week'],p['completed_game_week'],p['selection']),(2026,6,5,'manual'))
        self.assertEqual(run['trigger'],'manual')

    def test_verified_success_logs_elapsed_and_monitoring(self):
        run=self.finish(dict(execution_verified=True,execution_state='completed',producer_result=dict(complete=True)))
        self.assertEqual((run['state'],run['verification_state']),('SUCCESS','verified'))
        self.assertTrue(run['started_at'] and run['ended_at'])
        self.assertGreaterEqual(json.loads(run['result'])['elapsed_seconds'],0)
        self.assertIn('Fixture producer stage',Path(run['log_path']).read_text())
        self.assertIsNone(progress_percent(run))
        rows=operation_rows(self.store,list(self.controller.operations.values()),self.params,'real')
        self.assertEqual(rows[0]['status'],'VERIFIED SUCCESS')
        self.assertNotEqual(rows[0]['last_verified_execution'],'Unknown')
        self.assertIn('unattended disabled',rows[0]['next_execution'])
        self.assertEqual(tv_model(self.store,load_operations())['entries'][0]['state'],'VERIFIED SUCCESS')

    def test_exit_zero_without_validation_fails_and_persists_attention(self):
        run=self.finish(dict(execution_verified=False,execution_state='completed',error='Hash mismatch',execution=dict(exit_code=0)))
        self.assertEqual((run['state'],run['verification_state']),('FAILED','failed'))
        self.assertIn('Hash mismatch',run['error'])
        self.assertTrue(self.store.problems())
        self.assertFalse(self.store.rows('SELECT * FROM run_dependencies'))

    def test_unsafe_partial_write_has_no_retry(self):
        run=self.finish(dict(execution_verified=False,execution_state='failed',error='recovery_required',retry_safe=False))
        self.assertEqual(run['state'],'FAILED')
        for _ in range(10):self.controller.tick()
        self.assertEqual(len(self.store.recent()),1)

    def test_transient_preflight_retry_once_after_five_minutes(self):
        failure=dict(execution_verified=False,execution_state='failed',error='temporary source connection',retry_safe=True)
        with patch.object(self.controller.weekly,'execute',return_value=failure):
            job=self.submit()
            for _ in range(100):
                self.controller.tick();time.sleep(.002)
                p=json.loads(self.store.run(job)['parameters'])
                if p.get('retry_count'):break
            self.assertEqual(self.store.run(job)['state'],'QUEUED')
            self.assertTrue(290 < (datetime.fromisoformat(p['retry_at'])-datetime.now(timezone.utc)).total_seconds() <= 300)
            for _ in range(5):self.controller.tick()
            self.assertEqual(self.store.run(job)['state'],'QUEUED')
            p['retry_at']='2000-01-01T00:00:00+00:00'
            self.store.execute('UPDATE runs SET parameters=? WHERE id=?',(json.dumps(p),job))
            for _ in range(100):
                self.controller.tick();time.sleep(.002)
                if self.store.run(job)['state']=='FAILED':break
            self.assertEqual(self.store.run(job)['state'],'FAILED')
            self.assertEqual(json.loads(self.store.run(job)['parameters'])['retry_count'],1)

    def test_crash_recovery_preserves_pending_and_fails_uncertain_execution(self):
        job=self.submit();self.store.recover(preserve_pending=True)
        self.assertEqual(self.store.run(job)['state'],'QUEUED')
        self.controller.tick();self.store.recover(preserve_pending=True)
        self.assertEqual(self.store.run(job)['state'],'FAILED')
        self.assertFalse(json.loads(self.store.run(job)['result'])['execution_verified'])
        self.assertTrue(self.store.problems())

    def test_restart_preserves_history_and_schema(self):
        run=self.finish(dict(execution_verified=True,execution_state='completed'))
        count=len(self.store.rows('SELECT * FROM events'))
        self.store.close();self.store=Store(self.root/'state',self.workflows);self.controller.store=self.store
        self.assertEqual(self.store.run(run['id'])['state'],'SUCCESS')
        self.assertEqual(len(self.store.rows('SELECT * FROM events')),count)
        self.assertEqual(self.store.rows('PRAGMA integrity_check')[0]['integrity_check'],'ok')

    def test_weekly_policy_disabled_and_all_missing_weeks_represented(self):
        plan=weekly_plan(self.app,NOW)
        self.assertTrue(UNATTENDED_ENABLED)
        self.assertFalse(plan['enabled'])
        self.assertEqual([p['completed_game_week'] for p in plan['periods']],list(range(7,0,-1)))
        self.assertTrue(all(p['selection']=='automatic' for p in plan['periods']))
        self.controller.weekly_scheduling_tick(NOW)
        self.assertFalse(self.store.recent())
        self.assertEqual(POLICIES[1]['at'],'09:00')
        self.assertEqual(POLICIES[1]['weekday'],1)
        self.assertNotIn('windows',POLICIES[1])

    def test_monday_reconciles_previous_eligible_week_and_new_tuesday_rolls(self):
        monday=weekly_plan(self.app,datetime(2026,10,26,16,tzinfo=timezone.utc))
        tuesday=weekly_plan(self.app,NOW)
        self.assertEqual(monday['periods'][0]['completed_game_week'],6)
        self.assertEqual(tuesday['periods'][0]['completed_game_week'],7)

    def test_catch_up_authenticates_each_period_before_queuing_missing(self):
        periods=weekly_plan(self.app,NOW)['periods']
        done=Future();done.set_result([(p,dict(authenticated_saved_output=p['completed_game_week']!=5,source_ready=True)) for p in periods])
        self.controller.weekly_reconcile_future=done
        self.store.set_setting('option1_automation_enabled',True)
        with patch('mini_hq.weekly.UNATTENDED_ENABLED',True),patch.object(self.controller,'submit',return_value=123) as submit:
            self.controller.weekly_scheduling_tick(NOW)
            self.assertEqual(submit.call_count,1)
            self.assertEqual(submit.call_args.args[2]['week'],6)
            self.assertEqual(submit.call_args.kwargs['trigger'],'catch_up')
        records=self.store.rows("SELECT * FROM reconciliation WHERE context!='automatic'")
        self.assertEqual(len(records),len(periods))

    def test_unsafe_failed_week_blocks_automatic_reexecution(self):
        run=self.finish(dict(execution_verified=False,execution_state='failed',retry_safe=False,error='uncertain transaction'))
        p=resolve(OP,dict(season=2026,week=6),calendar=CALENDAR,now=NOW)
        done=Future();done.set_result([(p,dict(authenticated_saved_output=False,source_ready=True))])
        self.controller.weekly_reconcile_future=done
        self.store.set_setting('option1_automation_enabled',True)
        with patch('mini_hq.weekly.UNATTENDED_ENABLED',True),patch.object(self.controller,'submit') as submit:
            self.controller.weekly_scheduling_tick(NOW)
            submit.assert_not_called()
        self.assertTrue(any('manual reconciliation' in r['message'] for r in self.store.problems()))

    def test_process_arguments_windowless_and_nonce_bound(self):
        period=resolve(OP,dict(season=2026,week=6),calendar=CALENDAR,now=NOW)
        def child(command, **kwargs):
            self.assertEqual(Path(command[0]),Path(self.app['source_interpreter']))
            self.assertEqual(Path(kwargs['cwd']),self.root/'producer')
            self.assertIn('-B',command);self.assertIn('-I',command)
            self.assertEqual(command[command.index('--completed-week')+1],'5')
            self.assertEqual(command[command.index('--report-week')+1],'6')
            self.assertEqual(kwargs['env']['DEN_FANTASY_SEASON'],'2026')
            token=command[command.index('--request-id')+1]
            envelope=dict(kind='result',request_id=token,season=2026,reporting_week=6,completed_game_week=5,execution_verified=True)
            return SimpleNamespace(pid=111,stdout=io.StringIO(json.dumps(envelope)+'\n'),wait=lambda:0)
        with patch('mini_hq.weekly.subprocess.Popen',side_effect=child):
            result=self.controller.weekly.invoke('execute',period)
        self.assertTrue(result['execution_verified'])
        self.assertEqual(result['execution']['exit_code'],0)

    def test_process_zero_stale_or_missing_envelope_cannot_authenticate(self):
        period=resolve(OP,dict(season=2026,week=6),calendar=CALENDAR,now=NOW)
        for output in ('',json.dumps(dict(kind='result',request_id='old',season=2026,reporting_week=6,completed_game_week=5,execution_verified=True))):
            with patch('mini_hq.weekly.subprocess.Popen',return_value=SimpleNamespace(pid=1,stdout=io.StringIO(output),wait=lambda:0)):
                self.assertFalse(self.controller.weekly.invoke('execute',period)['execution_verified'])

    def test_verified_week_six_bridge_envelope_reaches_controller_history(self):
        from mini_hq import weekly_bridge
        self.params.update(week=7)
        verified=dict(season=2026,completed_game_week=6,execution_verified=True,
                      execution_state='completed',verification_state='verified',
                      publication=dict(generation='generations/fixture-week-six',sha256='fixture'),
                      producer_result=dict(complete=True,season=2026,week=6,provider='nflverse'))
        def fixture_child(command, **kwargs):
            stdout=io.StringIO()
            with patch.object(sys,'argv',command[6:]),patch.object(weekly_bridge,'run',return_value=verified),redirect_stdout(stdout):
                code=weekly_bridge.main()
            return SimpleNamespace(pid=111,stdout=io.StringIO(stdout.getvalue()),wait=lambda:code)
        with patch('mini_hq.weekly.subprocess.Popen',side_effect=fixture_child):
            job=self.submit()
            for _ in range(100):
                self.controller.tick();time.sleep(.002)
                if self.store.run(job)['state'] in ('SUCCESS','FAILED'):break
        run=self.store.run(job)
        self.assertEqual((run['state'],run['verification_state']),('SUCCESS','verified'))
        result=json.loads(run['result'])
        self.assertEqual((result['season'],result['reporting_week'],result['completed_game_week']),(2026,7,6))
        self.assertEqual(result['request_id'],result['execution']['request_id'])
        self.assertTrue(result['execution_verified'])
        self.assertGreaterEqual(result['elapsed_seconds'],0)
        self.assertEqual(operation_rows(self.store,load_operations(),self.params,'real')[0]['last_verified_execution'],run['ended_at'])

    def test_pending_producer_lock_and_unresolved_journal_block(self):
        project=self.root/'producer'
        lock=project/'data/.step1_refresh.lock';lock.parent.mkdir();lock.touch()
        with self.assertRaisesRegex(ValueError,'lock exists'):no_pending_writes(project,2026)
        lock.unlink()
        journal=project/'weekly_performance/_internal/publications/2026/transactions/x/journal.json'
        journal.parent.mkdir(parents=True);journal.write_text('{"state":"recovery_required"}')
        with self.assertRaisesRegex(ValueError,'Unresolved'):no_pending_writes(project,2026)
        journal.write_text('{"state":"committed"}');no_pending_writes(project,2026)


class CompletionContractTests(unittest.TestCase):
    """Exercise HQ's binding checks around the producer's authoritative validators."""
    def test_bridge_main_emits_overlapping_verified_identity_once(self):
        from mini_hq import weekly_bridge
        argv=['bridge','execute','--project','fixture','--season','2026','--report-week','7',
              '--completed-week','6','--request-id','request-six','--lease','fixture']
        verified=dict(season=2026,completed_game_week=6,execution_verified=True,execution_state='completed')
        stdout=io.StringIO()
        with patch.object(sys,'argv',argv),patch.object(weekly_bridge,'run',return_value=verified),redirect_stdout(stdout):
            code=weekly_bridge.main()
        self.assertEqual(code,0)
        result=json.loads(stdout.getvalue())
        self.assertEqual((result['kind'],result['season'],result['reporting_week'],result['completed_game_week']),('result',2026,7,6))
        self.assertEqual(result['request_id'],'request-six')
        self.assertTrue(result['execution_verified'])

    def test_bridge_main_rejects_conflicting_completion_identity(self):
        from mini_hq import weekly_bridge
        argv=['bridge','execute','--project','fixture','--season','2026','--report-week','7',
              '--completed-week','6','--request-id','request-six','--lease','fixture']
        for field,value in (('season',2025),('completed_game_week',5),('reporting_week',8),('request_id','stale')):
            stdout=io.StringIO()
            with self.subTest(field=field),patch.object(sys,'argv',argv),patch.object(weekly_bridge,'run',return_value={field:value,'execution_verified':True}),redirect_stdout(stdout):
                self.assertEqual(weekly_bridge.main(),1)
            failure=json.loads(stdout.getvalue())
            self.assertEqual(failure['kind'],'failure')
            self.assertFalse(failure['retry_safe'])
            self.assertIn('identity does not match',failure['error'])

    def test_retry_classification_requires_known_transient_and_no_writer(self):
        from urllib.error import HTTPError, URLError
        for code in (408,429,500,502,503,504):
            self.assertTrue(retry_safe_failure(HTTPError('fixture',code,'',None,None),False))
        for error in (HTTPError('fixture',404,'',None,None),ValueError('validation'),OSError('uncertain'),URLError('unknown cause')):
            self.assertFalse(retry_safe_failure(error,False))
        self.assertTrue(retry_safe_failure(URLError(TimeoutError()),False))
        self.assertFalse(retry_safe_failure(TimeoutError(),True))

    def test_windows_producer_lease_blocks_a_second_writer(self):
        import msvcrt
        with tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp') as temporary:
            project=Path(temporary);lease=project/'lease'
            args=SimpleNamespace(project=str(project),season=2026,report_week=7,completed_week=6,action='execute',lease=str(lease))
            workflow=ModuleType('weekly_performance.workflow');workflow.refresh_week=Mock()
            with lease.open('w+b') as held:
                held.write(b'0');held.flush();held.seek(0)
                msvcrt.locking(held.fileno(),msvcrt.LK_NBLCK,1)
                with patch.dict('sys.modules',{'weekly_performance.workflow':workflow}),patch('mini_hq.weekly_bridge.no_pending_writes'),patch('mini_hq.weekly_bridge.publication',return_value=(None,None)),patch('mini_hq.weekly_bridge.source_availability',return_value={}),patch('mini_hq.weekly_bridge.emit'):
                    with self.assertRaises(OSError):run(args)
                workflow.refresh_week.assert_not_called()

    def test_committed_generation_authentication_and_tamper_cases(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp') as temporary:
            project=Path(temporary)
            base=project/'weekly_performance/_internal/publications/2026'
            root=base/'generations/new';root.mkdir(parents=True)
            transaction=base/'transactions/new';transaction.mkdir(parents=True)
            info=dict(generation='generations/new',sha256='manifest-hash')
            journal=dict(state='committed',season=2026,weeks=[5],next_pointer=dict(weeks={'5':info}))
            path=transaction/'journal.json';path.write_text(json.dumps(journal))
            public=project/'data/2026/weekly_performance/week_05'
            result=dict(complete=True,season=2026,week=5,provider='nflverse',folder=str(root),public_folder=str(public),transaction=str(transaction))
            pub=ModuleType('weekly_performance.publication')
            pub.owner=lambda *a:base;pub.public_week=lambda *a:public;pub.source_snapshot=lambda *a:project/'sources'
            sources=ModuleType('weekly_performance.sources')
            started=datetime.now(timezone.utc)-timedelta(seconds=10)
            manifest=dict(files={'stats':dict(retrieved_at=datetime.now(timezone.utc).isoformat())})
            sources.Sources=lambda *a:SimpleNamespace(manifest=manifest)
            sources.routes=lambda *a:{'stats':'fixture'}
            with patch.dict('sys.modules',{'weekly_performance.publication':pub,'weekly_performance.sources':sources}),patch('mini_hq.weekly_bridge.publication',return_value=((root,{},dict(publication_policy=dict(publishable=True))),info)):
                good=verify_completion(project,2026,5,result,None,started)
                self.assertTrue(good['execution_verified'])
                for field,value in (('complete',False),('season',2025),('week',6),('provider','legacy'),('folder',str(project/'old')),('transaction',str(base/'transactions/wrong')),('public_folder',str(project/'wrong'))):
                    with self.subTest(field=field),self.assertRaises(ValueError):
                        verify_completion(project,2026,5,dict(result,**{field:value}),None,started)
                with self.assertRaisesRegex(ValueError,'No new'):
                    verify_completion(project,2026,5,result,info,started)
                for state in ('prepared','recovery_required','rolled_back'):
                    path.write_text(json.dumps(dict(journal,state=state)))
                    with self.assertRaises(ValueError):verify_completion(project,2026,5,result,None,started)
                path.write_text(json.dumps(journal))
                manifest['files']['stats']['retrieved_at']='2020-01-01T00:00:00+00:00'
                with self.assertRaisesRegex(ValueError,'does not belong'):
                    verify_completion(project,2026,5,result,None,started)

    def test_bridge_calls_only_original_refresh_with_explicit_completed_week(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp') as temporary:
            project=Path(temporary)
            args=SimpleNamespace(project=str(project),season=2026,report_week=7,completed_week=6,action='execute',lease=str(project/'lease'))
            workflow=ModuleType('weekly_performance.workflow');workflow.refresh_week=Mock(return_value=dict(complete=True))
            with patch.dict('sys.modules',{'weekly_performance.workflow':workflow}),patch('mini_hq.weekly_bridge.no_pending_writes'),patch('mini_hq.weekly_bridge.publication',return_value=(None,None)),patch('mini_hq.weekly_bridge.source_availability',return_value={}),patch('mini_hq.weekly_bridge.verify_completion',return_value=dict(execution_verified=True)),patch('mini_hq.weekly_bridge.emit'):
                result=run(args)
            workflow.refresh_week.assert_called_once_with(2026,6,project=project)
            self.assertTrue(result['execution_verified'])

    def test_source_availability_blocks_missing_delayed_and_truncated_results(self):
        fields=['season','game_type','week','game_id','home_team','away_team','home_score','away_score','gameday','gametime']
        rows=[dict(zip(fields,['2026','REG',str(week),f'{week}_{team}',f'T{team}',f'T{team+1}','0','21','2026-10-11','13:00']))
              for week in range(1,18) for team in range(0,32,2)]
        sources=ModuleType('weekly_performance.sources');sources.routes=lambda season:{'schedules.csv':'https://fixture.invalid/schedule'}
        def check(data):
            out=io.StringIO();writer=csv.DictWriter(out,fieldnames=fields);writer.writeheader();writer.writerows(data)
            response=Mock();response.__enter__=Mock(return_value=io.BytesIO(out.getvalue().encode()));response.__exit__=Mock(return_value=False)
            with patch.dict('sys.modules',{'weekly_performance.sources':sources}),patch('urllib.request.urlopen',return_value=response),patch('mini_hq.weekly_bridge.datetime',wraps=datetime) as clock:
                clock.now.return_value=NOW
                return source_availability(Path('.'),2026,5)
        self.assertEqual(check(rows)['scheduled_games'],16)
        for changes in ({'home_score':''},{'gameday':'2026-10-28'},{'gametime':''}):
            altered=[dict(r,**changes) if r['week']=='5' else r for r in rows]
            with self.subTest(changes=changes),self.assertRaises(ValueError):check(altered)
        with self.assertRaisesRegex(ValueError,'incomplete'):check(rows[:-1])


class WeeklyGuiTests(unittest.TestCase):
    setUp=WeeklyFixture.setUp
    tearDown=WeeklyFixture.tearDown
    def test_confirmation_cancel_and_confirm_preserve_displayed_period(self):
        import tkinter as tk
        from mini_hq.gui import Application
        self.app.update(season=2026,week=6)
        root=tk.Tk();root.withdraw()
        application=Application(root,self.app,self.workflows,self.controller,self.store)
        try:
            application.open_operations_board();board=application.operations_board
            board.choose(OPTION);board=board.open_details();board.mode.set('real');board.refresh()
            self.assertNotIn('disabled',board.run_now.state())
            period=resolve(OP,self.params,calendar=CALENDAR,now=NOW)
            preview=dict(period=period,rerun=True,expected_outputs='Six CSVs and producer publication evidence')
            for confirm in (False,True):
                with patch.object(self.controller.weekly,'preview',return_value=preview),patch('mini_hq.operations_ui.messagebox.askyesno',return_value=confirm) as dialog,patch('mini_hq.weekly.subprocess.Popen',side_effect=AssertionError('Live execution forbidden')):
                    board.run_selected()
                    deadline=time.monotonic()+3
                    while board.preview_pending and time.monotonic()<deadline:
                        root.update();time.sleep(.02)
                    self.assertFalse(board.preview_pending)
                    self.assertIn('Reporting week: 6',dialog.call_args.args[1])
                    self.assertIn('completed game week: 5',dialog.call_args.args[1])
                    self.assertIn('RERUN',dialog.call_args.args[1])
                self.assertEqual(len(self.store.recent()),int(confirm))
            self.assertEqual(json.loads(self.store.recent()[0]['parameters'])['week'],6)
            self.assertEqual(self.store.recent()[0]['state'],'QUEUED')
        finally:
            application.close()
