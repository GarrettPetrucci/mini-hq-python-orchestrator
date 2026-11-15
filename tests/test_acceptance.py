"""One-request permission and read-only owner identity; no production application."""
from concurrent.futures import Future
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import types
import sys
import unittest
from unittest.mock import Mock,patch
from uuid import uuid4
from mini_hq.config import ROOT,load_config,load_operations
from mini_hq.controller import Controller
from mini_hq.store import Store
from mini_hq import profiles
from mini_hq.acceptance import ManualAcceptance,owner_binding,PREFIX
from mini_hq.background import BackgroundHost
from mini_hq.owner import OwnerIdentity,loaded_code,process_identity,pipe_server_pid,release_id
from mini_hq.readiness import validate,probe
from mini_hq.__main__ import InstanceLock


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.app,self.workflows=load_config();self.app=dict(self.app,source_project=str(self.root/'den'))
        self.store=Store(self.root/'state',self.workflows);self.addCleanup(self.store.close)
        self.c=Controller(self.store,self.app,self.workflows,preserve_pending=True);self.addCleanup(self.c.shutdown)
        self.owner=dict(session_id=uuid4().hex,pid=123,process=dict(pid=123,created_ticks=42,image='fixture.exe',windows_session=1),
            state_directory=str(self.store.directory),release_id='fixture-release',loaded_code_id='fixture-loaded-code')
        self.ready=dict(ready=True,owner=self.owner,instance_lock_owned=True,gui_controller_attached=True,release_current=True)
        self.m=ManualAcceptance(self.c,lambda:self.ready);self.c.manual_acceptance=self.m
        self.message=dict(expected_owner=owner_binding(self.owner),request_id=uuid4().hex,
            operation_id=profiles.OPTION,season=2026,approved=True,approval_reference='OFFLINE synthetic approval')

    def arm(self,**values):
        message=dict(self.message,**values)
        message['approval_reference'] += ':'+str(message['request_id'])
        return self.m.arm(message)
    def submit(self,armed=None,**values):
        armed=armed or self.arm()
        return self.m.consume(dict(action='submit',token=armed['token'],request_id=armed['request_id'],
            operation_id=profiles.OPTION,season=2026,production_confirmed=True,week=7,**values))
    def record(self):return self.store.setting(PREFIX+self.message['request_id'])
    def gates_off(self):
        self.assertFalse(self.c.operations[profiles.OPTION]['production_enabled'])
        self.assertFalse(self.store.setting(profiles.MANUAL_SETTING,False))
        self.assertFalse(self.store.setting(profiles.AUTOMATION_SETTING,False))
        self.assertFalse(profiles.UNATTENDED_ENABLED)
    def finish(self,rid,*,verified=True,proof=True):
        def execution(params,progress):
            context=dict(request_id=params['request_id'],operation_id=profiles.OPTION,season=2026,
                expected_previous_generation='a'*64,acquisition_started_at='2026-10-26T12:00:00+00:00',
                acquisition_deadline_at='2026-10-26T13:00:00+00:00')
            progress('Synthetic request context',dict(kind='request_context',context=context))
            receipt=dict(authenticated=True,current_required=True,context=context,generation='b'*64,transaction='c'*32) if proof else {}
            return dict(execution_verified=verified,execution_state='completed' if verified else 'review_required',receipt=receipt,retry_safe=False)
        with patch.object(self.c.profiles,'execute',side_effect=execution):
            for _ in range(100):
                self.c.tick()
                if self.store.run(rid)['state'] in ('SUCCESS','FAILED'):break
                time.sleep(.004)
        return self.store.run(rid)


class PermissionTests(Fixture):
    def test_single_use_request_without_changing_general_gates(self):
        self.store.set_setting('option1_automation_enabled',True)
        armed=self.arm();self.gates_off()
        rid=self.submit(armed)['run_id'];self.gates_off()
        self.assertFalse(self.m.status()['armed']);self.assertEqual(self.record()['admission_outcome'],'admitted')
        with self.assertRaises(PermissionError):self.m.consume({})
        with self.assertRaises(PermissionError):self.arm()
        with self.assertRaises(PermissionError):self.c.submit(profiles.OPTION,'real',dict(season=2026,week=8,production_confirmed=True))
        self.assertTrue(self.store.setting('option1_automation_enabled'))
        self.assertEqual(self.finish(rid)['state'],'SUCCESS')
        self.assertEqual(self.record()['phase'],'finished');self.gates_off()
        self.assertEqual(len(self.store.recent()),1)

    def test_missing_false_or_invalid_approval_is_rejected(self):
        for values in (dict(approved=False),dict(approved=1),dict(approval_reference=''),dict(approval_reference=None)):
            with self.subTest(values=values),self.assertRaises(PermissionError):self.m.arm(dict(self.message,**values))
        self.assertIsNone(self.record());self.gates_off()

    def test_wrong_uuid_operation_and_season_never_arm(self):
        for values in (dict(request_id='invalid'),dict(operation_id='refresh_weekly_data'),dict(season=2025),dict(season='2026')):
            with self.subTest(values=values),self.assertRaises((PermissionError,ValueError,TypeError)):self.arm(**values)
        self.assertFalse(self.m.status()['armed'])

    def test_stale_owner_session_pid_and_release_are_rejected(self):
        for key,value in (('session_id',uuid4().hex),('pid',999),('release_id','old')):
            binding=owner_binding(self.owner);binding[key]=value
            with self.subTest(key=key),self.assertRaises(PermissionError):self.arm(expected_owner=binding)
        self.ready['ready']=False
        with self.assertRaises(PermissionError):self.arm()

    def test_mismatch_on_submission_spends_authorization(self):
        for key,value in (('request_id',uuid4().hex),('operation_id','refresh_weekly_data'),('season',2025),('token','wrong'),('production_confirmed',False)):
            self.message['request_id']=uuid4().hex;armed=self.arm()
            follow=dict(token=armed['token'],request_id=armed['request_id'],operation_id=profiles.OPTION,season=2026,production_confirmed=True,week=7)
            follow[key]=value
            with self.subTest(key=key),self.assertRaises(PermissionError):self.m.consume(follow)
            self.assertFalse(self.m.status()['armed'])
            with self.assertRaises(PermissionError):self.arm()
        self.assertEqual(self.store.recent(),[])

    def test_expiration_cancellation_and_reused_authorization(self):
        armed=self.arm();self.m._active.deadline=time.monotonic()-1
        with self.assertRaises(PermissionError):self.submit(armed)
        self.message['request_id']=uuid4().hex;self.arm();self.m.close('Explicit cancellation before submit')
        self.assertEqual(self.record()['phase'],'closed')
        with self.assertRaises(PermissionError):self.arm()
        self.gates_off()

    def test_no_spoofed_serialized_acceptance_binding(self):
        armed=self.arm();permit=self.m._active
        params=dict(season=2026,week=7,production_confirmed=True,request_id=armed['request_id'],manual_acceptance=self.m.binding(permit))
        with self.assertRaises(PermissionError):self.c.submit(profiles.OPTION,'real',params)
        with self.assertRaises(PermissionError):self.c.submit(profiles.OPTION,'real',params,_acceptance=object())
        self.m.close('Fixture cleanup')

    def test_existing_season_review_hold_rejects_admission(self):
        rid=self.submit()['run_id'];self.store.transition(rid,'FAILED','Synthetic uncertain earlier writer')
        self.m.finish(self.store.run(rid))
        self.message['request_id']=uuid4().hex;armed=self.arm()
        with self.assertRaises(PermissionError):self.submit(armed)
        self.assertEqual(len(self.store.recent()),1)
        self.assertFalse(self.m.status()['armed']);self.gates_off()

    def test_active_other_request_is_not_relabelled_or_duplicated(self):
        first=self.submit()['run_id'];original=self.store.run(first)['parameters']
        self.message['request_id']=uuid4().hex;armed=self.arm()
        with self.assertRaises(PermissionError):self.submit(armed)
        self.assertEqual(self.store.run(first)['parameters'],original)
        self.assertEqual(len(self.store.recent()),1)

    def test_success_failure_and_uncertainty_do_not_reopen_permission(self):
        rid=self.submit()['run_id'];run=self.finish(rid,verified=False)
        self.assertEqual(run['state'],'FAILED');self.assertEqual(self.record()['phase'],'review_required')
        self.assertFalse(self.m.status()['armed']);self.gates_off()
        self.assertFalse(json.loads(run['result'])['retry_safe'])

    def test_exit_success_without_durable_proof_stays_hold(self):
        rid=self.submit()['run_id'];run=self.finish(rid,verified=True,proof=False)
        self.assertEqual(run['state'],'FAILED');self.assertFalse(json.loads(run['result'])['execution_verified'])
        self.assertEqual(self.record()['phase'],'review_required')

    def test_close_does_not_kill_admitted_worker(self):
        rid=self.submit()['run_id'];self.m.close('Synthetic IPC disconnection after admission')
        self.ready['ready']=False
        self.assertEqual(self.finish(rid)['state'],'SUCCESS')
        self.gates_off()

    def test_restart_never_restores_queued_or_running_permission(self):
        rid=self.submit()['run_id'];params=self.store.run(rid)['parameters']
        self.store.recover(preserve_pending=True)
        self.assertEqual(self.store.run(rid)['state'],'FAILED')
        self.assertEqual(self.store.run(rid)['parameters'],params)
        newer=ManualAcceptance(self.c,lambda:self.ready)
        self.c.manual_acceptance=newer
        self.assertFalse(newer.status()['armed']);self.assertEqual(newer.status()['admitted_run_ids'],[])
        self.assertEqual(self.record()['phase'],'review_required')
        with self.assertRaises(PermissionError):newer.arm(self.message)

    def test_restart_closes_armed_unsubmitted_permission(self):
        self.arm();newer=ManualAcceptance(self.c,lambda:self.ready)
        self.assertFalse(newer.status()['armed']);self.assertEqual(self.record()['phase'],'closed')
        with self.assertRaises(PermissionError):newer.arm(self.message)

    def test_owner_lost_before_submit_closes_permission(self):
        armed=self.arm();self.ready['ready']=False
        with self.assertRaises(PermissionError):self.submit(armed)
        self.assertFalse(self.m.status()['armed']);self.assertEqual(self.store.recent(),[])

    def test_audit_failure_during_arm_is_unavailable_and_gates_stay_off(self):
        with patch.object(self.store,'set_setting',side_effect=OSError('Synthetic metadata failure')):
            with self.assertRaises(OSError):self.arm()
        self.assertFalse(self.m.status()['armed']);self.assertTrue(self.m.faulted)
        with self.assertRaises(PermissionError):self.arm()
        self.gates_off()

    def test_audit_failure_during_closure_revokes_before_persistence(self):
        self.arm()
        with patch.object(self.store,'set_setting',side_effect=OSError('Synthetic close failure')):self.m.close('Cancel')
        self.assertFalse(self.m.status()['armed']);self.assertTrue(self.m.faulted);self.gates_off()
        with self.assertRaises(PermissionError):self.m.consume({})

    def test_audit_failure_after_admission_keeps_only_admitted_run(self):
        armed=self.arm();original=self.store.set_setting
        def save(key,value):
            if key.startswith(PREFIX) and value['phase']=='closed':raise OSError('Synthetic closure audit failure')
            return original(key,value)
        with patch.object(self.store,'set_setting',side_effect=save):rid=self.submit(armed)['run_id']
        self.assertTrue(self.m.faulted);self.assertFalse(self.m.status()['armed'])
        self.assertEqual(self.finish(rid)['state'],'SUCCESS');self.gates_off()

    def test_exception_after_partial_hq_insert_retains_review_hold(self):
        armed=self.arm();original=self.c.submit
        def partial(*args,**kwargs):original(*args,**kwargs);raise OSError('Synthetic lost admission result')
        with patch.object(self.c,'submit',side_effect=partial),self.assertRaises(OSError):self.submit(armed)
        self.assertEqual(self.store.recent()[0]['state'],'FAILED')
        self.assertFalse(self.m.status()['armed']);self.assertEqual(self.m.status()['admitted_run_ids'],[])

    def test_option1_priority_shared_resource_and_disabled_automatic(self):
        rid=self.submit()['run_id'];self.gates_off()
        weekly=self.store.execute("INSERT INTO runs(workflow,operation_id,mode,state,parameters,created_at,updated_at,message) VALUES(?,?,?,?,?,?,?,?)",
            ('weekly_data','refresh_weekly_data','real','QUEUED',json.dumps(dict(season=2026,week=7)),'fixture','fixture','fixture'))
        self.assertFalse(self.c._capacity(self.store.run(rid)))
        self.store.transition(weekly,'RUNNING','Synthetic weekly owns resource')
        self.assertFalse(self.c._capacity(self.store.run(rid)))
        self.store.transition(weekly,'SUCCESS','Synthetic weekly release')
        self.assertTrue(self.c._capacity(self.store.run(rid)))
        self.store.transition(rid,'RUNNING','Synthetic profile owns resource')
        self.store.execute("UPDATE runs SET state='QUEUED' WHERE id=?",(weekly,))
        self.assertFalse(self.c._capacity(self.store.run(weekly)))
        with self.assertRaises(PermissionError):self.c.submit(profiles.OPTION,'real',dict(season=2026,week=7),trigger='catch_up')

    def test_drain_closes_unsubmitted_capability_and_retains_admitted_evidence(self):
        self.arm();self.c.begin_drain();self.assertFalse(self.m.status()['armed'])
        self.assertFalse(self.c.accepting);self.gates_off()

    def test_same_approval_reference_cannot_be_used_for_another_uuid(self):
        self.m.arm(self.message);self.m.close('Synthetic cancellation')
        changed=dict(self.message,request_id=uuid4().hex)
        with self.assertRaisesRegex(PermissionError,'Approval reference'):self.m.arm(changed)

    def test_release_changed_after_admission_blocks_before_writer(self):
        rid=self.submit()['run_id'];self.ready['release_current']=False
        with patch.object(self.c.profiles,'execute') as execute:self.c.tick()
        execute.assert_not_called();self.assertEqual(self.store.run(rid)['state'],'FAILED')
        self.assertEqual(self.record()['phase'],'review_required')


class SessionTests(Fixture):
    def host(self):
        host=BackgroundHost.__new__(BackgroundHost);host.controller=self.c
        return host
    def connection(self,follow=None):
        conn=Mock();conn.poll.return_value=True
        conn.recv_bytes.side_effect=lambda n:json.dumps(follow).encode()
        return conn
    def test_explicit_cancel_and_disconnect_before_submission(self):
        conn=self.connection(dict(action='cancel'))
        self.assertTrue(self.host().acceptance_session(conn,self.message)['cancelled'])
        self.assertFalse(self.m.status()['armed'])
        self.message['request_id']=uuid4().hex;self.message['approval_reference']='OFFLINE second approval'
        conn=self.connection();conn.recv_bytes.side_effect=EOFError('client disappeared')
        with self.assertRaises(EOFError):self.host().acceptance_session(conn,self.message)
        self.assertFalse(self.m.status()['armed']);self.assertEqual(self.store.recent(),[])
    def test_disconnect_while_sending_authorization_never_runs_writer(self):
        conn=self.connection();conn.send_bytes.side_effect=BrokenPipeError('lost client')
        with self.assertRaises(BrokenPipeError):self.host().acceptance_session(conn,self.message)
        self.assertFalse(self.m.status()['armed']);self.gates_off()
    def test_connection_expiry_closes_permission(self):
        conn=self.connection();conn.poll.return_value=False
        with self.assertRaises(TimeoutError):self.host().acceptance_session(conn,self.message)
        self.assertFalse(self.m.status()['armed'])
    def test_ipc_submit_then_lost_ack_preserves_one_admitted_run(self):
        conn=self.connection()
        def receive(n):
            armed=json.loads(conn.send_bytes.call_args.args[0])['armed']
            return json.dumps(dict(action='submit',token=armed['token'],request_id=armed['request_id'],
                operation_id=profiles.OPTION,season=2026,production_confirmed=True,week=7)).encode()
        conn.recv_bytes.side_effect=receive
        result=self.host().acceptance_session(conn,self.message)
        self.assertTrue(result['admission_closed']);conn.close()
        self.assertEqual(self.finish(result['run_id'])['state'],'SUCCESS');self.assertEqual(len(self.store.recent()),1)

    def test_background_host_attaches_inactive_control_only_with_owner_lock(self):
        root=object();application=Mock(root=root,controller=self.c,store=self.store)
        def identity(host,lock):return types.SimpleNamespace(identity=self.owner,snapshot=lambda:dict(self.ready))
        with patch('mini_hq.owner.OwnerIdentity',side_effect=identity):
            host=BackgroundHost(root,application,self.c,self.store,tray_factory=Mock(),owner_lock=Mock())
        snapshot=host.handle(dict(command='readiness',challenge='fresh'))
        self.assertTrue(snapshot['acceptance_control']['available']);self.assertFalse(snapshot['acceptance_control']['armed'])
        self.assertEqual(snapshot['challenge'],'fresh');self.gates_off()
        self.assertEqual(self.store.rows('SELECT * FROM background_settings'),[])


class OwnerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
    def test_os_process_identity_uses_creation_clock_and_image(self):
        value=process_identity(os.getpid())
        self.assertEqual(value['pid'],os.getpid());self.assertGreater(value['created_ticks'],0)
        self.assertTrue(Path(value['image']).is_file())
    def test_native_authenticated_pipe_reports_actual_server_pid(self):
        from multiprocessing.connection import Listener,Client
        address=r'\\.\pipe\MiniHQ-OFFLINE-'+uuid4().hex;auth=os.urandom(32)
        listener=Listener(address,family='AF_PIPE',authkey=auth);errors=[]
        def serve():
            try:
                with listener.accept() as conn:conn.send_bytes(b'fixture')
            except Exception as exc:errors.append(str(exc))
        thread=threading.Thread(target=serve);thread.start()
        try:
            with Client(address,family='AF_PIPE',authkey=auth) as conn:
                self.assertEqual(pipe_server_pid(conn),os.getpid());self.assertEqual(conn.recv_bytes(),b'fixture')
        finally:thread.join(2);listener.close()
        self.assertEqual(errors,[])
    def test_instance_lock_ownership_is_not_pid_file_presence(self):
        lock=InstanceLock(self.root)
        try:
            self.assertTrue(lock.owned(self.root))
            with self.assertRaises(RuntimeError):InstanceLock(self.root)
        finally:lock.close()
        self.assertFalse(lock.owned(self.root))
    def reply(self):
        sources={'fixture-source':'a'*64};process=dict(pid=123,created_ticks=1,image='fixture.exe',windows_session=1)
        owner=dict(pid=123,process=process,session_id=uuid4().hex,project_root=str(ROOT),state_directory=str(ROOT/'runtime'),
            executable=str(ROOT/'.venv/Scripts/pythonw.exe'),release_id=release_id(sources),loaded_code_matches_source=True,
            loaded_callable_count=1,loaded_code_id='fixture')
        return dict(owner=owner,ready=True,instance_lock_owned=True,gui_controller_attached=True,challenge='fresh'),sources,process
    def test_valid_pid_with_wrong_owner_runtime_release_or_creation_is_rejected(self):
        original,sources,process=self.reply()
        with patch('mini_hq.readiness.process_identity',return_value=process),patch('mini_hq.readiness.release_sources',return_value=sources):
            self.assertTrue(validate(original,ROOT/'runtime',123,'fresh')['ready'])
            for key,value in (('pid',124),('process',dict(process,created_ticks=99)),('state_directory',str(self.root)),('release_id','wrong')):
                reply=deepcopy(original);reply['owner'][key]=value
                with self.subTest(key=key),self.assertRaises(ValueError):validate(reply,ROOT/'runtime',123,'fresh')
            reply=deepcopy(original);reply['challenge']='cached'
            with self.assertRaises(ValueError):validate(reply,ROOT/'runtime',123,'fresh')
    def test_unavailable_owner_probe_never_initializes_store_or_launches(self):
        with patch('mini_hq.readiness.Client',side_effect=FileNotFoundError('no pipe')),patch('mini_hq.store.Store',side_effect=AssertionError('No Store')):
            (self.root/'controller.key').write_bytes(b'synthetic')
            result=probe(self.root)
        self.assertFalse(result['ready']);self.assertEqual(result['error_type'],'FileNotFoundError')

    def test_invalid_pipe_authentication_is_not_owner_readiness(self):
        from multiprocessing import AuthenticationError
        (self.root/'controller.key').write_bytes(b'fixture secret')
        with patch('mini_hq.readiness.Client',side_effect=AuthenticationError('Wrong owner authentication')):
            result=probe(self.root)
        self.assertFalse(result['ready']);self.assertEqual(result['error_type'],'AuthenticationError')
    def test_loaded_callable_mismatch_is_detected(self):
        path=self.root/'fixture.py';path.write_text('def value():\n    return 1\n')
        module=types.ModuleType('mini_hq.offline_identity_fixture');module.__file__=str(path)
        exec(compile(path.read_bytes(),str(path),'exec'),module.__dict__)
        sys.modules[module.__name__]=module
        try:
            self.assertNotIn(module.__name__+':value',loaded_code()['mismatches'])
            path.write_text('def value():\n    return 2\n')
            self.assertIn(module.__name__+':value',loaded_code()['mismatches'])
        finally:del sys.modules[module.__name__]
    def test_loaded_identity_matches_gui_modules_without_opening_tk(self):
        import mini_hq.gui
        self.assertEqual(loaded_code()['mismatches'],[])

    def test_module_launched_as_main_is_in_loaded_identity(self):
        path=self.root/'boot.py';path.write_text('def boot():\n    return 1\n')
        module=types.ModuleType('__main__');module.__file__=str(path)
        module.__spec__=types.SimpleNamespace(name='mini_hq.offline_boot_fixture')
        exec(compile(path.read_bytes(),str(path),'exec'),module.__dict__)
        previous=sys.modules['__main__'];sys.modules['__main__']=module
        try:self.assertIn('mini_hq.offline_boot_fixture:boot',loaded_code()['callables'])
        finally:sys.modules['__main__']=previous
    def test_owner_requires_lock_live_controller_and_same_gui_store(self):
        root=object();runtime=self.root/'runtime';runtime.mkdir()
        controller=Mock(accepting=True,draining=False);controller.thread.is_alive.return_value=True
        store=Mock(directory=runtime);controller.store=store
        app=Mock(root=root,controller=controller,store=store)
        host=Mock(application=app,controller=controller,store=store,root=root,ready=True,closed=False,exiting=False,visible=True)
        lock=InstanceLock(runtime)
        try:
            captured_code=loaded_code()
            # Simulated fixture config replaces release_sources; preserve the
            # genuine pre-mock loaded-code observation rather than attesting mocks.
            with patch('mini_hq.owner.loaded_code',return_value=captured_code),patch('mini_hq.owner.ROOT',self.root),patch('mini_hq.owner.release_sources',return_value={'x':'hash'}),patch('sys.executable',str(self.root/'.venv/Scripts/pythonw.exe')):
                owner=OwnerIdentity(host,lock)
                self.assertTrue(owner.snapshot()['ready'],owner.snapshot()['reasons'])
                host.application.store=object();self.assertFalse(owner.snapshot()['ready'])
                host.application.store=store;controller.draining=True;self.assertFalse(owner.snapshot()['ready'])
                controller.draining=False;lock.close();self.assertFalse(owner.snapshot()['ready'])
        finally:
            if lock.held:lock.close()


class ClientTests(Fixture):
    def client(self,approved=True):
        from mini_hq.acceptance_client import ManualAcceptanceSession
        return ManualAcceptanceSession(expected_owner=owner_binding(self.owner),request_id=self.message['request_id'],
            approval_reference='OFFLINE client approval',approved=approved)
    def patches(self):
        from contextlib import ExitStack
        stack=ExitStack();self.addCleanup(stack.close)
        runtime=self.root/'runtime';runtime.mkdir(exist_ok=True);(runtime/'controller.key').write_bytes(b'fixture secret')
        stack.enter_context(patch('mini_hq.acceptance_client.ROOT',self.root))
        ready=dict(self.ready,acceptance_control=dict(available=True,faulted=False))
        stack.enter_context(patch('mini_hq.acceptance_client.probe',return_value=ready))
        stack.enter_context(patch('mini_hq.acceptance_client.pipe_server_pid',return_value=self.owner['pid']))
        stack.enter_context(patch('mini_hq.acceptance_client.process_identity',return_value=self.owner['process']))
        conn=Mock();conn.poll.return_value=True;reply={}
        def send(raw):
            payload=json.loads(raw)
            if payload.get('command')=='option2_acceptance':reply['value']=dict(armed=self.m.arm(payload))
            elif payload['action']=='submit':reply['value']=self.m.consume(payload)
            else:self.m.close('Fixture cancellation');reply['value']=dict(cancelled=True)
        conn.send_bytes.side_effect=send;conn.recv_bytes.side_effect=lambda n:json.dumps(reply['value']).encode()
        stack.enter_context(patch('mini_hq.acceptance_client.Client',return_value=conn))
        return conn
    def test_client_single_use_path_and_explicit_approval(self):
        self.patches()
        with self.assertRaises(PermissionError):self.client(approved=False).__enter__()
        with self.client() as session:
            rid=session.submit(week=7)['run_id']
            with self.assertRaises(PermissionError):session.submit(week=8)
        self.assertEqual(self.finish(rid)['state'],'SUCCESS');self.gates_off()
    def test_client_context_exit_cancels_without_submission(self):
        self.patches()
        with self.client():pass
        self.assertFalse(self.m.status()['armed']);self.assertEqual(self.store.recent(),[])
    def test_client_rejects_os_owner_change_before_arming(self):
        conn=self.patches()
        with patch('mini_hq.acceptance_client.process_identity',return_value=dict(self.owner['process'],created_ticks=999)):
            with self.assertRaises(PermissionError):self.client().__enter__()
        conn.send_bytes.assert_not_called();conn.close.assert_called_once();self.gates_off()
    def test_client_lost_ack_never_resends_and_preserves_admitted_request(self):
        conn=self.patches()
        with self.client() as session:
            conn.recv_bytes.side_effect=EOFError('Synthetic lost final acknowledgment')
            with self.assertRaises(EOFError):session.submit(week=7)
            with self.assertRaises(PermissionError):session.submit(week=7)
        self.assertEqual(conn.send_bytes.call_count,2)
        self.assertEqual(self.finish(self.store.recent()[0]['id'])['state'],'SUCCESS');self.gates_off()
