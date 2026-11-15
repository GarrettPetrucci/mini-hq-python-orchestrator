"""Option 2 offline controller, adapter and installed producer integration fixtures."""
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from mini_hq.config import ROOT, load_config, load_operations
from mini_hq.controller import Controller
from mini_hq.store import Store
from mini_hq import profiles
from mini_hq.profiles_bridge import run as bridge_run
from mini_hq.monitoring import activity_snapshot, operations_board_snapshot, progress_percent
from mini_hq.board_presenter import board_sections


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.app,self.workflows=load_config()
        self.app=dict(self.app,source_project=str(self.root/'den'))
        self.ops=load_operations()
        self.store=Store(self.root/'state',self.workflows,self.ops)
        self.addCleanup(self.store.close)
        self.c=Controller(self.store,self.app,self.workflows,operations=self.ops,preserve_pending=True)
        self.addCleanup(self.c.shutdown)
        self.params=dict(season=2026,week=7,production_confirmed=True)

    def enable_fixture_only(self):
        self.c.operations[profiles.OPTION]['production_enabled']=True
        self.store.set_setting(profiles.MANUAL_SETTING,True)

    def submit(self, **fields):
        return self.c.submit(profiles.OPTION,'real',dict(self.params,**fields))

    def context(self, rid):
        params=json.loads(self.store.run(rid)['parameters'])
        now=datetime.now(timezone.utc)
        return dict(request_id=params['request_id'],operation_id=profiles.OPTION,season=2026,
                    expected_previous_generation='a'*64,acquisition_started_at=now.isoformat(),
                    acquisition_deadline_at=(now+timedelta(hours=1)).isoformat())

    def test_both_authorizations_and_registry_remain_disabled(self):
        self.assertFalse(load_operations()[1]['production_enabled'])
        self.assertFalse(self.store.setting(profiles.MANUAL_SETTING,False))
        self.assertFalse(self.store.setting(profiles.AUTOMATION_SETTING,False))
        self.assertFalse(profiles.UNATTENDED_ENABLED)
        for trigger in ('manual','scheduled','catch_up'):
            with self.assertRaises(PermissionError):
                self.c.submit(profiles.OPTION,'real',self.params,trigger=trigger)
        self.c.operations[profiles.OPTION]['production_enabled']=True
        with self.assertRaises(PermissionError):self.submit()
        self.store.set_setting(profiles.AUTOMATION_SETTING,True)
        with self.assertRaises(PermissionError):
            self.c.submit(profiles.OPTION,'real',self.params,trigger='scheduled')
        self.assertEqual(self.store.recent(),[])

    def test_season_dedup_across_menu_weeks_and_persisted_uuid(self):
        self.enable_fixture_only()
        rid=self.submit()
        token=json.loads(self.store.run(rid)['parameters'])['request_id']
        self.assertEqual(self.submit(week=8),rid)
        self.assertEqual(self.submit(week=2,request_id=token),rid)
        self.assertEqual(len(self.store.recent()),1)
        with self.assertRaises(ValueError):self.submit(season=2025)
        self.store.transition(rid,'FAILED','fixture uncertainty')
        self.assertEqual(self.submit(request_id=token,week=9),rid)
        with self.assertRaisesRegex(PermissionError,'review'):self.submit(week=10)

    def test_confirmation_dispatch_revocation_pause_and_drain(self):
        self.enable_fixture_only()
        with self.assertRaises(PermissionError):self.submit(production_confirmed=False)
        rid=self.submit()
        self.store.set_setting(profiles.MANUAL_SETTING,False)
        self.c.tick()
        self.assertEqual(self.store.run(rid)['state'],'FAILED')
        self.c.begin_drain()
        with self.assertRaises(PermissionError):self.submit()
        self.assertTrue(self.c.drained())

    def test_option1_priority_and_shared_resource_capacity(self):
        self.enable_fixture_only()
        profile=self.submit()
        # Fixture insert avoids any calendar/network/Option 1 configuration changes.
        weekly=self.store.execute("INSERT INTO runs(workflow,operation_id,mode,state,parameters,created_at,updated_at,message) VALUES(?,?,?,?,?,?,?,?)",
            ('weekly_data','refresh_weekly_data','real','QUEUED',json.dumps(self.params),'fixture','fixture','fixture'))
        self.assertFalse(self.c._capacity(self.store.run(profile)))
        order=[]
        def advance(run):
            order.append(run['operation_id'])
            self.store.transition(run['id'],'RUNNING','fixture reservation')
        with patch.object(self.c,'_advance',side_effect=advance):self.c.tick()
        self.assertEqual(order,['refresh_weekly_data'])
        self.store.transition(weekly,'SUCCESS','fixture release')
        self.assertTrue(self.c._capacity(self.store.run(profile)))
        self.store.transition(profile,'RUNNING','fixture profile owns resource')
        self.store.execute("UPDATE runs SET state='QUEUED' WHERE id=?",(weekly,))
        self.assertFalse(self.c._capacity(self.store.run(weekly)))

    def test_worker_context_persistence_completion_and_no_progress_invention(self):
        self.enable_fixture_only()
        rid=self.submit()
        thread_ids=[]
        def execute(params,progress):
            thread_ids.append(threading.get_ident())
            ctx=self.context(rid)
            progress('fixture context',dict(kind='request_context',context=ctx))
            self.assertEqual(json.loads(self.store.run(rid)['parameters'])['execution_context'],ctx)
            receipt=dict(authenticated=True,current_required=True,context=ctx,generation='b'*64,transaction='c'*32)
            return dict(execution_verified=True,execution_state='completed',receipt=receipt)
        with patch.object(self.c.profiles,'execute',side_effect=execute):
            for _ in range(100):
                self.c.tick()
                if self.store.run(rid)['state']=='SUCCESS':break
                time.sleep(.005)
        run=self.store.run(rid)
        self.assertEqual(run['state'],'SUCCESS')
        self.assertIsNone(progress_percent(run))
        self.assertNotEqual(thread_ids,[threading.get_ident()])
        self.assertIn('request_context',Path(run['log_path']).read_text())

    def test_unverified_exit_or_forged_worker_result_holds_without_retry(self):
        self.enable_fixture_only();rid=self.submit()
        future=Future();future.set_result(dict(execution_verified=True,execution_state='completed',receipt={}))
        self.c.tick();self.c.production_jobs[rid]=future;self.c.tick()
        self.assertEqual(self.store.run(rid)['state'],'FAILED')
        self.assertEqual(self.store.run(rid)['verification_state'],'review_required')
        self.assertTrue(self.store.problems())
        with self.assertRaises(PermissionError):self.submit()

    def test_revocation_during_prepare_prevents_producer_spawn(self):
        self.enable_fixture_only();rid=self.submit()
        reached=[]
        def execute(params,progress):
            self.store.set_setting(profiles.MANUAL_SETTING,False)
            progress('fixture prepared',dict(kind='request_context',context=self.context(rid)))
            reached.append('writer would start')
        with patch.object(self.c.profiles,'execute',side_effect=execute):
            for _ in range(100):
                self.c.tick()
                if self.store.run(rid)['state']=='FAILED':break
                time.sleep(.005)
        self.assertEqual(reached,[])
        self.assertEqual(self.store.run(rid)['state'],'FAILED')

    def test_restart_pending_identity_and_uncertain_surviving_child(self):
        self.enable_fixture_only();rid=self.submit()
        self.store.recover(preserve_pending=True)
        self.assertEqual(self.store.run(rid)['state'],'QUEUED')
        self.store.transition(rid,'RUNNING','fixture child launched')
        ctx=self.context(rid)
        params=json.loads(self.store.run(rid)['parameters']);params['execution_context']=ctx
        self.store.execute('UPDATE runs SET parameters=? WHERE id=?',(json.dumps(params),rid))
        self.store.event(self.store.run(rid),'fixture unresolved child',data=dict(pid=12345))
        self.store.recover(preserve_pending=True)
        run=self.store.run(rid)
        self.assertEqual(run['state'],'FAILED')
        self.assertEqual(json.loads(run['parameters'])['execution_context'],ctx)
        self.assertIn('12345',Path(run['log_path']).read_text())
        self.assertFalse(json.loads(run['result'])['execution_verified'])
        with self.assertRaises(PermissionError):self.submit(week=8)

    def test_shutdown_waits_for_active_writer_and_drain_retains_pending(self):
        self.enable_fixture_only();rid=self.submit()
        self.c.tick()
        started=threading.Event();release=threading.Event()
        def child():
            started.set();release.wait(3)
        self.c.executor=ThreadPoolExecutor(max_workers=1)
        self.c.production_jobs[rid]=self.c.executor.submit(child)
        self.assertTrue(started.wait(1))
        self.c.begin_drain();self.assertFalse(self.c.drained())
        closer=threading.Thread(target=self.c.shutdown);closer.start()
        time.sleep(.03);self.assertTrue(closer.is_alive())
        release.set();closer.join(2);self.assertFalse(closer.is_alive())
        self.assertEqual(self.store.run(rid)['state'],'FAILED')

    def test_saved_master_and_execution_history_are_separate_across_weeks(self):
        self.store.execute('INSERT INTO operation_inspections VALUES(?,?,?,?,?,?,?)',
            (profiles.OPTION,2026,2,'',None,'2026-10-26T12:00:00+00:00',json.dumps(dict(verified=True,publications=[
                dict(authenticated=True,published_at='2026-10-25T12:00:00+00:00')]))))
        request=dict(parameters=dict(season=2026,week=8),operation_id=profiles.OPTION)
        snapshot=activity_snapshot(self.store,self.ops,self.app,self.c)
        payload=operations_board_snapshot(self.store,self.ops,request,self.app,snapshot)
        row=payload['selected']['row']
        self.assertEqual(row['employee'],'Abby')
        self.assertEqual(row['table']['last_ran'],'No real run')
        self.assertEqual(row['table']['next_sort'],'')
        self.assertEqual(row['last_verified_execution'],'Unknown')
        self.assertTrue(row['saved_authenticated'])
        self.assertNotEqual(row['freshness'],'Unknown')
        text=json.dumps(board_sections(payload))
        self.assertIn('Season-wide master; no execution week',text)
        self.assertIn('OPTION 2 PRODUCTION AUTHORIZATION',text)
        self.assertEqual(self.store.recent(),[])

    def test_disabled_option2_still_shows_real_failure_and_history(self):
        self.enable_fixture_only();rid=self.submit()
        self.store.transition(rid,'RUNNING','fixture child')
        self.store.transition(rid,'FAILED','fixture uncertain publication',result=dict(execution_verified=False,execution_state='review_required'))
        self.c.operations[profiles.OPTION]['production_enabled']=False
        request=dict(parameters=dict(season=2026,week=8),operation_id=profiles.OPTION)
        snapshot=activity_snapshot(self.store,self.ops,self.app,self.c)
        payload=operations_board_snapshot(self.store,self.ops,request,self.app,snapshot)
        self.assertEqual(payload['selected']['row']['table']['status'],'Failed')
        self.assertEqual(payload['selected']['last_real']['run_id'],rid)
        self.assertEqual(payload['selected']['history']['runs'][0]['run_id'],rid)
        self.assertEqual(payload['selected']['row']['table']['next_sort'],'')

    def test_run_now_remains_disabled_without_tk_or_desktop(self):
        from mini_hq.operations_ui import OperationDetails
        details=Mock(registry={profiles.OPTION:self.c.operations[profiles.OPTION]},
            preview_pending=False,pending_submit=None)
        details.selected.return_value=profiles.OPTION
        details.application.controller.accepting=True
        OperationDetails.update_actions(details)
        self.assertEqual(details.run_now.configure.call_args.kwargs['state'],'disabled')
        self.assertIn('production authorization',details.action_reason.configure.call_args.kwargs['text'])


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.ctx=dict(request_id=uuid4().hex,operation_id=profiles.OPTION,season=2026,
            expected_previous_generation='a'*64,acquisition_started_at='2026-10-26T12:00:00+00:00',
            acquisition_deadline_at='2026-10-26T13:00:00+00:00')

    def simulate(self, receipt=None, writer_code=0, proof_code=0, progress=None):
        adapter=profiles.ProfileAdapter({})
        order=[]
        def invoke(action,season,context=None,progress=None):
            order.append(action)
            if action=='prepare':result=dict(season=2026,expected_previous_generation='a'*64)
            elif action=='execute':result={}
            else:
                result=dict(authenticated=True,current_required=True,context=context,generation='b'*64,transaction='c'*32)
                if receipt is not None:result.update(receipt)
            return dict(code=writer_code if action=='execute' else proof_code if action=='authenticate' else 0,
                        result=result,execution=dict(action=action))
        with patch.object(adapter,'invoke',side_effect=invoke):
            result=adapter.execute(dict(season=2026,request_id=self.ctx['request_id']),progress or Mock())
        self.assertEqual(order,['prepare','execute','authenticate'])
        return result

    def test_authentication_after_exit_zero_and_postcommit_failure(self):
        self.assertTrue(self.simulate()['execution_verified'])
        result=self.simulate(writer_code=1)
        self.assertTrue(result['execution_verified']);self.assertTrue(result['committed_despite_producer_error'])

    def test_bad_or_missing_receipt_never_verified_and_never_retry_safe(self):
        for fields in (dict(authenticated=False),dict(current_required=False),dict(context=self.ctx),
                       dict(generation='a'*64),dict(transaction=''),dict(context=None)):
            with self.subTest(fields=fields):
                result=self.simulate(receipt=fields)
                self.assertFalse(result['execution_verified']);self.assertFalse(result['retry_safe'])
        self.assertFalse(self.simulate(proof_code=1)['execution_verified'])

    def test_context_persisted_before_writer_and_failure_stops_before_spawn(self):
        adapter=profiles.ProfileAdapter({})
        with patch.object(adapter,'invoke',return_value=dict(code=0,result=dict(season=2026,expected_previous_generation='a'*64))) as invoke:
            with self.assertRaisesRegex(OSError,'persistence'):
                adapter.execute(dict(season=2026,request_id=uuid4().hex),Mock(side_effect=OSError('persistence failed')))
            self.assertEqual(invoke.call_count,1)
        with self.assertRaisesRegex(ValueError,'never replay'):
            adapter.execute(dict(season=2026,request_id=uuid4().hex,execution_context=self.ctx),Mock())

    def test_explicit_interpreter_cwd_season_output_and_callback_failure_wait(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp') as tmp:
            project=Path(tmp);interpreter=project/'venv/Scripts/python.exe'
            interpreter.parent.mkdir(parents=True);interpreter.touch()
            adapter=profiles.ProfileAdapter(dict(source_project=str(project),source_interpreter=str(interpreter)))
            child=Mock(pid=54321,stdout=io.StringIO('producer output\n'+json.dumps(dict(kind='result',action='execute',result={}))+'\n'))
            child.wait.return_value=0
            with patch('mini_hq.profiles.subprocess.Popen',return_value=child) as popen:
                result=adapter.invoke('execute',2026,self.ctx,Mock())
                command=popen.call_args.args[0]
                self.assertEqual(command[0],str(interpreter.resolve()))
                self.assertEqual(popen.call_args.kwargs['cwd'],project.resolve())
                self.assertIn('--season',command);self.assertIn('2026',command)
                self.assertEqual(json.loads(command[-1]),self.ctx)
                self.assertEqual(result['execution']['pid'],54321)
            child.stdout=io.StringIO('producer output\n')
            with patch('mini_hq.profiles.subprocess.Popen',return_value=child):
                with self.assertRaises(OSError):adapter.invoke('execute',2026,self.ctx,Mock(side_effect=OSError('log failed')))
            self.assertEqual(child.wait.call_count,2)


class InstalledProducerTests(unittest.TestCase):
    """Use the installed Part 1 synthetic 32-team builder, without staging source."""
    def setUp(self):
        from player_profiles.tests.test_execution import ExecutionTests
        self.f=ExecutionTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def test_real_bridge_live_only_route_and_independent_receipt(self):
        baseline=bridge_run('prepare',self.f.project,2026)
        self.assertEqual(baseline['expected_previous_generation'],self.f.baseline.name)
        self.assertTrue(bridge_run('execute',self.f.project,2026,self.f.ctx)['producer_returned'])
        receipt=bridge_run('authenticate',self.f.project,2026,self.f.ctx)
        self.assertTrue(profiles.verified_receipt(receipt,self.f.ctx))
        with self.assertRaises(ValueError):bridge_run('prepare',self.f.project,2025)

    def test_bridge_rejects_wrong_context_fields_and_partial_receipts(self):
        bridge_run('execute',self.f.project,2026,self.f.ctx)
        for key,value in (('request_id',uuid4().hex),('season',2025),('operation_id','refresh_weekly_data'),('expected_previous_generation','0'*64)):
            with self.subTest(key=key),self.assertRaises((ValueError,OSError)):
                bridge_run('authenticate',self.f.project,2026,dict(self.f.ctx,**{key:value}))
        from player_profiles.execution import _claim_path
        claim=json.loads(_claim_path(self.f.project,self.f.ctx).read_bytes())
        receipt=self.f.project/'player_profiles/_internal/master/transactions'/claim['transaction']/'completion.json'
        receipt.unlink()
        with self.assertRaises(OSError):bridge_run('authenticate',self.f.project,2026,self.f.ctx)

    def test_adapter_to_installed_api_pipeline_and_same_request_report_failure(self):
        adapter=profiles.ProfileAdapter({});events=[]
        original_write=Path.write_bytes
        def failed_report(path,data):
            if path.name=='last_refresh_report.json':raise OSError('postcommit report failure')
            return original_write(path,data)
        def invoke(action,season,context=None,progress=None):
            if context:
                self.f.clock=(datetime.fromisoformat(context['acquisition_started_at'])+timedelta(seconds=1)).isoformat()
            try:
                with patch.object(Path,'write_bytes',failed_report):
                    result=bridge_run(action,self.f.project,season,context)
                code=0
            except OSError:
                code=1;result=None
            return dict(code=code,result=result,execution=dict(action=action))
        with patch.object(adapter,'invoke',side_effect=invoke):
            result=adapter.execute(dict(season=2026,request_id=uuid4().hex),lambda stage,data:events.append(data))
        self.assertTrue(result['execution_verified'])
        self.assertTrue(result['committed_despite_producer_error'])
        self.assertEqual(result['receipt']['context'],events[0]['context'])

    def test_unknown_external_lock_is_never_removed_or_retried(self):
        from weekly_performance.locking import lock_path
        path=lock_path(self.f.project);path.write_text('unknown external child')
        count=self.f.fetches
        for action in ('prepare','execute','authenticate'):
            with self.subTest(action=action),self.assertRaises(ValueError):
                bridge_run(action,self.f.project,2026,self.f.ctx)
            self.assertEqual(path.read_text(),'unknown external child')
        self.assertEqual(count,self.f.fetches)
