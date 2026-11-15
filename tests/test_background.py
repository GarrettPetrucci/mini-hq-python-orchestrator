"""Phase 3A offline engine/policy checks; no producers or startup registration."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch,Mock
from mini_hq.config import ROOT,load_config
from mini_hq.controller import Controller
from mini_hq.store import Store
from mini_hq.scheduling import evaluate,daily_slot,reconcile
from mini_hq.startup import StartupManager
from mini_hq.monitoring import tv_model
from mini_hq.gui import Application
from mini_hq.background import BackgroundHost


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tests/.tmp')
        self.app,self.workflows=load_config()
        self.store=Store(Path(self.temp.name),self.workflows)
        self.controller=Controller(self.store,self.app,self.workflows,demo_step_seconds=0,preserve_pending=True)
        self.params=dict(season=2026,week=7)

    def tearDown(self):
        self.controller.shutdown()
        self.store.close()
        self.temp.cleanup()

    def submit(self,target,**values):
        return self.controller.submit(target,'demo',dict(self.params,**values))

    def test_queue_dispatches_at_most_two_light_jobs(self):
        ids=[self.submit(op) for op in ('build_best_team','calculate_target_share','refresh_player_profiles')]
        self.controller.tick()
        self.assertEqual([self.store.run(i)['state'] for i in ids],['RUNNING','RUNNING','QUEUED'])
        for _ in range(20):
            self.controller.tick()
            self.assertLessEqual(len(self.store.rows("SELECT 1 FROM runs WHERE state='RUNNING'")),2)
        self.assertTrue(all(self.store.run(i)['state']=='SUCCESS' for i in ids))

    def test_ollama_resource_is_exclusive_and_light_job_can_coexist(self):
        heavy=self.submit('prepare_injury_stories',phase='SATURDAY')
        for _ in range(30):
            self.controller.tick()
            if self.store.run(heavy)['state']=='QUEUED':
                break
        self.controller.tick()
        self.assertEqual(self.store.run(heavy)['state'],'RUNNING')
        second=self.controller.submit('prepare_injury_stories','read_only',dict(self.params,phase='SATURDAY'))
        light=self.submit('build_best_team')
        self.controller.tick()
        self.assertEqual(self.store.run(second)['state'],'QUEUED')
        self.assertEqual(self.store.run(light)['state'],'RUNNING')

    def test_manual_scheduled_and_dependency_triggers_and_timestamps(self):
        manual=self.submit('build_best_team')
        parent=self.submit('prepare_injury_stories',phase='WEDNESDAY')
        dependency=self.store.run(parent)['dependency_id']
        now=datetime(2026,10,21,15,tzinfo=timezone.utc)
        self.controller.save_schedule('refresh_player_profiles',dict(enabled=True,mode='demo',interval_minutes=60,weekdays=list(range(7))),now)
        self.controller.scheduling_tick(now+timedelta(hours=1))
        self.assertEqual(self.store.run(manual)['trigger'],'manual')
        self.assertEqual(self.store.run(dependency)['trigger'],'dependency')
        scheduled=self.store.rows("SELECT * FROM runs WHERE operation_id='refresh_player_profiles'")[0]
        self.assertEqual(scheduled['trigger'],'scheduled')
        for _ in range(30): self.controller.tick()
        run=self.store.run(manual)
        self.assertTrue(all(run[k] for k in ('queued_at','created_at','started_at','ended_at')))
        self.assertEqual(run['verification_state'],'simulated')
        self.assertTrue(json.loads(self.store.run(parent)['input_references']))

    def test_drain_finishes_running_rejects_new_and_retains_pending(self):
        ids=[self.submit(op) for op in ('build_best_team','calculate_target_share','refresh_player_profiles')]
        self.controller.tick(); self.controller.begin_drain()
        with self.assertRaises(PermissionError): self.submit('refresh_weekly_data')
        for _ in range(20): self.controller.tick()
        self.assertTrue(self.controller.drained())
        self.assertEqual([self.store.run(i)['state'] for i in ids],['SUCCESS','SUCCESS','QUEUED'])
        self.controller.shutdown()
        self.assertEqual(self.store.run(ids[2])['state'],'QUEUED')
        self.controller=Controller(self.store,self.app,self.workflows,demo_step_seconds=0,preserve_pending=True)
        for _ in range(10): self.controller.tick()
        self.assertEqual(self.store.run(ids[2])['state'],'SUCCESS')

    def test_interruption_fails_running_not_pending_and_persists_attention(self):
        ids=[self.submit(op) for op in ('build_best_team','calculate_target_share','refresh_player_profiles')]
        self.controller.tick()
        self.store.recover(preserve_pending=True)
        self.assertEqual([self.store.run(i)['state'] for i in ids],['FAILED','FAILED','QUEUED'])
        self.assertEqual(len(self.store.problems()),2)
        self.assertIn('!!!!!! MULTIPLE ERRORS',tv_model(self.store,list(self.controller.operations.values()))['header'])
        self.store.close(); self.store=Store(Path(self.temp.name),self.workflows); self.controller.store=self.store
        self.assertEqual(len(self.store.problems()),2)
        self.store.acknowledge(self.store.problems()[0]['id'])
        self.assertEqual(len(self.store.problems()),1)

    def test_paused_scheduling_persists_and_manual_requests_still_work(self):
        now=datetime(2026,10,21,15,tzinfo=timezone.utc)
        self.controller.save_schedule('refresh_player_profiles',dict(enabled=True,mode='demo',interval_minutes=60,weekdays=list(range(7))),now)
        self.controller.pause_scheduling(True)
        self.controller.scheduling_tick(now+timedelta(hours=1))
        self.assertFalse(self.store.recent())
        self.assertTrue(self.store.setting('scheduling_paused'))
        self.submit('build_best_team')
        self.assertEqual(len(self.store.recent()),1)
        self.controller.pause_scheduling(False)
        self.controller.scheduling_tick(now+timedelta(hours=1))
        self.assertEqual(len(self.store.recent()),2)

    def test_unvalidated_predecessor_and_failure_block_downstream_without_retry(self):
        parent=self.submit('prepare_injury_stories',phase='SATURDAY')
        child=self.store.run(parent)['dependency_id']
        self.store.transition(child,'SUCCESS','Unvalidated result: exit code only')
        self.controller.tick()
        self.assertEqual(self.store.run(parent)['state'],'FAILED')
        count=len(self.store.recent())
        for _ in range(20): self.controller.tick()
        self.assertEqual(count,len(self.store.recent()))

    def test_production_lock_applies_even_to_tampered_queue(self):
        with self.assertRaises(PermissionError): self.controller.submit('build_best_team','real',self.params)
        job=self.submit('build_best_team')
        self.store.execute("UPDATE runs SET mode='real' WHERE id=?",(job,))
        self.controller.tick()
        self.assertEqual(self.store.run(job)['state'],'FAILED')
        self.assertIn('Production',self.store.run(job)['error'])

    def test_async_inspections_overlap_without_blocking_dispatch(self):
        barrier=threading.Barrier(3)
        release=threading.Event()
        def harmless(*args):
            barrier.wait(timeout=5)
            release.wait(timeout=5)
            return dict(inspection_complete=True,verified=False,summary='Fixture only')
        adapter=Mock(); adapter.inspect.side_effect=harmless
        try:
            with patch('mini_hq.controller.InspectionAdapter',return_value=adapter):
                ids=[self.controller.submit(op,'read_only',self.params) for op in ('build_best_team','calculate_target_share')]
                self.controller.start()
                barrier.wait(timeout=5)
                self.assertEqual(len(self.store.rows("SELECT * FROM runs WHERE state='RUNNING'")),2)
                self.controller.begin_drain()
                self.assertFalse(self.controller.drained())
                release.set()
                deadline=time.monotonic()+5
                while time.monotonic()<deadline and not self.controller.drained():
                    time.sleep(0.02)
                self.assertTrue(self.controller.drained())
                self.assertTrue(all(self.store.run(i)['state']=='SUCCESS' for i in ids))
        finally:
            release.set()

    def test_reconciliation_coalesces_context_and_never_runs_production(self):
        for _ in range(3): reconcile(self.store,self.controller.operations,self.app)
        rows=self.store.rows('SELECT * FROM reconciliation')
        self.assertEqual(len(rows),14)
        self.assertFalse(self.store.recent())
        self.assertTrue(all(json.loads(r['decision'])['decision'] in ('locked','inactive') for r in rows))
        for option in (1,2,3):
            result=evaluate(option,datetime.now(timezone.utc),eligible=False,overdue=True,production_enabled=True)
            self.assertEqual(result['decision'],'ineligible')
            result=evaluate(option,datetime.now(timezone.utc),eligible=True,overdue=True,production_enabled=True)
            self.assertEqual(result['decision'],'eligible_catch_up')
        self.assertEqual(evaluate(4,datetime.now(timezone.utc),eligible=True,overdue=True,production_enabled=True)['decision'],'review')

    def test_phase3a_migration_backs_up_and_preserves_history(self):
        run=self.submit('build_best_team')
        count=len(self.store.rows('SELECT * FROM events'))
        self.store.execute('PRAGMA user_version=2')
        self.store.close()
        self.store=Store(Path(self.temp.name),self.workflows)
        self.controller.store=self.store
        self.assertEqual(self.store.run(run)['state'],'QUEUED')
        self.assertEqual(len(self.store.rows('SELECT * FROM events')),count)
        self.assertEqual(self.store.rows('PRAGMA user_version')[0]['user_version'],3)
        self.assertTrue(list(Path(self.temp.name).glob('pre_phase3a_*.sqlite3')))

    def test_window_x_hides_and_reopening_shares_controller_and_board(self):
        class FakeTray:
            def __init__(self,enqueue):
                self.thread=Mock(); self.thread.is_alive.return_value=False
                self.hwnd=None
            def start(self): pass
            def stop(self): pass
        root=tk.Tk()
        application=Application(root,self.app,self.workflows,self.controller,self.store)
        host=BackgroundHost(root,application,self.controller,self.store,tray_factory=FakeTray)
        try:
            host.start()
            root.update()
            root.eval(root.protocol('WM_DELETE_WINDOW'))
            self.assertEqual(root.state(),'withdrawn')
            self.assertTrue(self.controller.thread.is_alive())
            host.open(); root.update()
            self.assertEqual(root.state(),'normal')
            self.assertIs(application.controller,self.controller)
            application.open_operations_board()
            board=application.operations_board
            board.choose('build_best_team'); board=board.open_details(); board.demo()
            deadline=time.monotonic()+3
            while board.pending_submit is not None and time.monotonic()<deadline:
                root.update();time.sleep(.01)
            self.assertIsNone(board.pending_submit)
            self.assertEqual(self.store.recent()[0]['trigger'],'manual')
            self.assertEqual(self.store.recent()[0]['operation_id'],'build_best_team')
            board.mode.set('real'); board.refresh()
            self.assertIn('disabled',board.run_now.state())
            application.open_settings(); root.update()
            host.hide(); root.update()
            self.assertEqual(application.settings.state(),'withdrawn')
            host.open(); application.open_settings(); root.update()
            self.assertEqual(application.settings.state(),'normal')
        finally:
            host.cleanup()
            self.controller.begin_drain()
            # These are harmless simulations; finish their drain deterministically.
            for _ in range(30): self.controller.tick()
            application.close()

    def test_eastern_daily_slots_handle_dst_and_2030_schedule(self):
        before=datetime(2026,3,7,23,tzinfo=timezone.utc)
        after=datetime(2026,3,8,23,tzinfo=timezone.utc)
        self.assertEqual(daily_slot(before,'13:00').hour,18)
        self.assertEqual(daily_slot(after,'13:00').hour,17)
        self.assertEqual(daily_slot(datetime(2026,11,1,23,tzinfo=timezone.utc),'13:00').hour,18)
        self.assertEqual(daily_slot(datetime(2026,10,22,23,tzinfo=timezone.utc),'20:30'),datetime(2026,10,22,0,30,tzinfo=timezone.utc))

    def test_startup_actions_are_explicit_and_verified_with_no_registration(self):
        manager=StartupManager()
        self.assertIn('pythonw.exe',str(manager.python))
        self.assertIn('--background',manager.arguments)
        with patch.object(manager,'_run',return_value={'exists':False,'enabled':False,'verified':False}) as runner:
            manager.status()
            self.assertNotIn('Register-ScheduledTask',runner.call_args.args[0])
        with patch.object(manager,'_run',return_value={}) as runner, patch.object(manager,'status',return_value={'enabled':True,'verified':True}):
            manager.set_enabled(True)
            script=runner.call_args.args[0]
            self.assertIn('-RunLevel Limited',script)
            self.assertIn('-LogonType Interactive',script)
            self.assertIn('-MultipleInstances IgnoreNew',script)
        with patch.object(manager,'_run',return_value={}) as runner, patch.object(manager,'status',return_value={'enabled':False}):
            manager.set_enabled(False)
            self.assertIn('Disable-ScheduledTask',runner.call_args.args[0])
