import hashlib
import json
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from mini_hq.adapters import ProductionAdapter, InspectionAdapter
from mini_hq.config import ROOT, load_config, validate_period
from mini_hq.controller import Controller
from mini_hq.gui import Application, status_rows
from mini_hq.scene import RoomRenderer, fit_image, tv_box, tv_hit, tv_lines
from mini_hq.store import Store
from mini_hq.__main__ import InstanceLock
from ui_helpers import wait_for


TEMP = ROOT/'tests/.tmp'
TEMP.mkdir(exist_ok=True)


class FoundationFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=TEMP)
        self.folder = Path(self.temp.name)
        self.app, self.workflows = load_config()
        self.store = Store(self.folder, self.workflows)
        self.controller = Controller(self.store, self.app, self.workflows, demo_step_seconds=0)
        self.parameters = dict(season=2026, week=7)

    def tearDown(self):
        self.controller.shutdown()
        self.store.close()
        self.temp.cleanup()

    def finish(self, count=15):
        for _ in range(count):
            self.controller.tick()


class FoundationTest(FoundationFixture, unittest.TestCase):
    def test_three_stable_workers(self):
        self.assertTrue({'consensus_rankings','injury_reports','website_publisher'}.issubset(w['id'] for w in self.workflows))
        self.assertTrue(all(not w['production_enabled'] and not w['schedule']['enabled'] for w in self.workflows))

    def test_background_and_aspect_ratio(self):
        renderer = RoomRenderer(ROOT, self.app)
        self.assertEqual(renderer.original.size, (1672, 941))
        fit = fit_image(renderer.original.size, (600, 320))
        self.assertLessEqual(fit.width, 600)
        self.assertLessEqual(fit.height, 320)
        self.assertAlmostEqual(fit.width/fit.height, 1672/941, delta=0.004)
        self.assertEqual(renderer.render((600,320), ['MINI HQ']).size, (600,320))

    def test_tv_position_scales_and_click_matches_letterbox(self):
        size = (1672, 941)
        box = tv_box(self.app, size)
        self.assertEqual(box, tuple(self.app['tv_screen']))
        fit = fit_image(size, (600,400))
        x = fit.x+(box[0]+box[2])/2*fit.scale_x
        y = fit.y+(box[1]+box[3])/2*fit.scale_y
        self.assertTrue(tv_hit(self.app, size, (600,400), x,y))
        self.assertFalse(tv_hit(self.app, size, (600,400), 1,1))
        doubled = tv_box(self.app, (3344,1882))
        self.assertEqual(doubled, tuple(x*2 for x in box))

    def test_overlay_does_not_change_original_art(self):
        renderer = RoomRenderer(ROOT, self.app)
        before = hashlib.sha256((ROOT/'assets/room_blank.png').read_bytes()).hexdigest()
        rendered = renderer.render(renderer.original.size, ['MINI HQ','ONLINE'])
        self.assertEqual(rendered.getpixel((500,500)), renderer.original.getpixel((500,500)))
        self.assertEqual(before, hashlib.sha256((ROOT/'assets/room_blank.png').read_bytes()).hexdigest())

    def test_demo_queued_running_progress_success(self):
        run = self.controller.submit('consensus_rankings','demo', self.parameters)
        self.assertEqual(self.store.run(run)['state'], 'QUEUED')
        self.controller.tick()
        self.assertEqual(self.store.run(run)['state'], 'RUNNING')
        self.controller.tick()
        self.assertGreater(self.store.run(run)['progress'], 5)
        self.finish()
        self.assertEqual(self.store.run(run)['state'], 'SUCCESS')
        self.assertIn('DEMO', '\n'.join(tv_lines(self.store,self.workflows)))
        self.assertEqual(self.store.rows('SELECT * FROM inspections'), [])

    def test_worker_failure_is_independent(self):
        injury = self.controller.submit('injury_reports','demo', dict(self.parameters,outcome='failure'))
        consensus = self.controller.submit('consensus_rankings','demo', self.parameters)
        self.finish()
        self.assertEqual(self.store.run(injury)['state'], 'FAILED')
        self.assertEqual(self.store.run(consensus)['state'], 'SUCCESS')
        states = {r[0]:r[2] for r in status_rows(self.store,self.workflows,'demo')}
        self.assertEqual(states['injury_reports'], 'FAILED')
        self.assertEqual(states['consensus_rankings'], 'SUCCESS')

    def test_demo_approval_can_be_granted(self):
        run = self.controller.submit('website_publisher','demo', dict(self.parameters,outcome='approval'))
        self.finish()
        self.assertEqual(self.store.run(run)['state'], 'APPROVAL_REQUIRED')
        self.assertEqual(self.store.run(run)['approval'], 'pending')
        self.controller.approve(run)
        self.assertEqual(self.store.run(run)['state'], 'SUCCESS')
        self.assertEqual(self.store.run(run)['approval'], 'approved')

    def test_demo_approval_rejection(self):
        run = self.controller.submit('injury_reports','demo',dict(self.parameters,outcome='approval'))
        self.finish()
        self.controller.approve(run, False)
        self.assertEqual(self.store.run(run)['state'], 'FAILED')
        self.assertEqual(self.store.run(run)['approval'], 'rejected')

    def test_invalid_approval_is_blocked(self):
        run = self.controller.submit('injury_reports','demo',self.parameters)
        with self.assertRaises(PermissionError):
            self.controller.approve(run)

    def test_duplicate_job_prevented(self):
        first = self.controller.submit('consensus_rankings','demo',self.parameters)
        self.assertEqual(first, self.controller.submit('consensus_rankings','demo',self.parameters))
        self.assertEqual(len(self.store.recent()), 1)
        with self.assertRaises(ValueError):
            self.controller.submit('consensus_rankings','demo',dict(self.parameters,week=8))

    def test_simultaneous_submissions_create_one_job(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            runs = list(pool.map(lambda _:self.controller.submit('consensus_rankings','demo',self.parameters),range(12)))
        self.assertEqual(len(set(runs)),1)
        self.assertEqual(len(self.store.recent()),1)

    def test_modes_have_independent_status(self):
        self.controller.submit('consensus_rankings','demo',self.parameters)
        self.assertEqual(status_rows(self.store,self.workflows,'read_only')[0][2], 'IDLE')
        real={r[0]:r[2] for r in status_rows(self.store,self.workflows,'real')}
        self.assertEqual(real['weekly_data'],'IDLE')
        self.assertTrue(all(state=='DISABLED' for key,state in real.items() if key!='weekly_data'))

    def test_dependency_waits_then_runs(self):
        parent = self.controller.submit('website_publisher','demo',dict(self.parameters,rankings_requested=True))
        child = self.store.run(parent)['dependency_id']
        self.assertEqual(self.store.run(parent)['state'], 'WAITING_FOR_DEPENDENCY')
        self.assertEqual(self.store.run(child)['workflow'], 'consensus_rankings')
        self.finish(25)
        self.assertEqual(self.store.run(parent)['state'], 'SUCCESS')
        self.assertEqual(self.store.run(child)['state'], 'SUCCESS')

    def test_dependency_failure_propagates_only_to_dependent(self):
        parent = self.controller.submit('website_publisher','demo',dict(self.parameters,rankings_requested=True,dependency_outcome='failure'))
        injury = self.controller.submit('injury_reports','demo',self.parameters)
        self.finish(25)
        self.assertEqual(self.store.run(parent)['state'], 'FAILED')
        self.assertEqual(self.store.run(injury)['state'], 'SUCCESS')

    def test_dependency_conflict_does_not_leave_orphaned_parent(self):
        self.controller.submit('consensus_rankings','demo',dict(self.parameters,week=8))
        with self.assertRaises(ValueError):
            self.controller.submit('website_publisher','demo',dict(self.parameters,rankings_requested=True))
        parent = next(r for r in self.store.recent() if r['workflow']=='website_publisher')
        self.assertEqual(parent['state'], 'FAILED')

    def test_persistence_and_structured_logs(self):
        run = self.controller.submit('consensus_rankings','demo',self.parameters)
        self.finish()
        self.store.close()
        self.store = Store(self.folder,self.workflows)
        self.controller.store = self.store
        self.assertEqual(self.store.run(run)['state'],'SUCCESS')
        logs = Path(self.store.run(run)['log_path']).read_text(encoding='utf-8').splitlines()
        self.assertEqual(json.loads(logs[-1])['state'],'SUCCESS')
        self.assertEqual(json.loads(logs[0])['mode'],'demo')

    def test_interrupt_recovery_and_pending_approval_persist(self):
        interrupted = self.controller.submit('consensus_rankings','demo',self.parameters)
        approval = self.controller.submit('injury_reports','demo',dict(self.parameters,outcome='approval'))
        self.store.transition(approval,'APPROVAL_REQUIRED','DEMO pending',approval='pending')
        self.controller = Controller(self.store,self.app,self.workflows)
        self.assertEqual(self.store.run(interrupted)['state'],'FAILED')
        self.assertEqual(self.store.run(approval)['state'],'APPROVAL_REQUIRED')

    def test_real_execution_locked_even_with_config_flag(self):
        self.workflows[0]['production_enabled'] = True
        with self.assertRaises(PermissionError):
            self.controller.submit('consensus_rankings','real',self.parameters)
        with self.assertRaises(PermissionError):
            self.controller.production.execute('anything')

    def test_parameter_validation(self):
        with self.assertRaises(ValueError):
            validate_period(dict(season=2026,week=19))
        with self.assertRaises(ValueError):
            self.controller.submit('unknown','demo',self.parameters)

    def test_disabled_scheduling_never_enqueues(self):
        self.controller.scheduling_tick(datetime.now(timezone.utc)+timedelta(days=30))
        self.assertEqual(self.store.recent(),[])
        self.assertEqual(self.store.rows('SELECT * FROM schedule_slots'),[])

    def test_enabled_schedule_deduplicates_current_slot(self):
        now = datetime(2026,10,21,15,tzinfo=timezone.utc)
        self.controller.save_schedule('consensus_rankings',dict(enabled=True,mode='demo',interval_minutes=60,weekdays=list(range(7))),now)
        self.controller.scheduling_tick(now+timedelta(hours=1))
        self.controller.scheduling_tick(now+timedelta(hours=1))
        self.assertEqual(len(self.store.recent()),1)
        self.assertEqual(len(self.store.rows('SELECT * FROM schedule_slots')),1)

    def test_sleep_records_missed_slots_without_catchup(self):
        now = datetime(2026,10,21,15,tzinfo=timezone.utc)
        self.controller.save_schedule('injury_reports',dict(enabled=True,mode='read_only',interval_minutes=60,weekdays=list(range(7))),now)
        self.controller.scheduling_tick(now+timedelta(hours=5))
        self.assertEqual(self.store.recent(),[])
        self.assertTrue(any('MISSED' in r['outcome'] for r in self.store.rows('SELECT * FROM schedule_slots')))

    def test_excluded_weekday_and_real_schedule_block(self):
        now = datetime(2026,10,21,15,tzinfo=timezone.utc) # Wednesday
        self.controller.save_schedule('injury_reports',dict(enabled=True,mode='read_only',interval_minutes=60,weekdays=[5]),now)
        self.controller.scheduling_tick(now+timedelta(hours=1))
        self.assertEqual(self.store.recent(),[])
        with self.assertRaises(PermissionError):
            self.controller.save_schedule('injury_reports',dict(enabled=True,mode='real',interval_minutes=60))

    def test_readonly_inspection_success_does_not_imply_publication(self):
        self.controller.inspector.inspect = lambda *a: dict(inspection_complete=True,verified=False,summary='No verified output',issues=['Missing receipt'])
        run = self.controller.submit('consensus_rankings','read_only',self.parameters)
        self.finish()
        self.assertEqual(self.store.run(run)['state'],'SUCCESS')
        self.assertFalse(json.loads(self.store.run(run)['result'])['verified'])

    def test_readonly_errors_fail_the_job(self):
        def broken(*args):
            raise ValueError('Authentication failed')
        self.controller.inspector.inspect = broken
        run = self.controller.submit('injury_reports','read_only',self.parameters)
        self.finish()
        self.assertEqual(self.store.run(run)['state'],'FAILED')
        self.assertIn('Authentication failed',self.store.run(run)['error'])

    def test_failed_inspector_keeps_execution_evidence(self):
        from mini_hq.adapters import InspectionError
        execution = dict(interpreter='fixture',cwd=str(self.folder),arguments=['fixture'],stdout='partial',stderr='error',exit_code=2)
        def broken(*args):
            raise InspectionError('Fixture subprocess failure',execution)
        self.controller.inspector.inspect = broken
        run = self.controller.submit('consensus_rankings','read_only',self.parameters)
        self.finish()
        result = json.loads(self.store.run(run)['result'])
        self.assertFalse(result['verified'])
        self.assertEqual(result['execution']['exit_code'],2)
        self.assertEqual(result['execution']['stdout'],'partial')

    def test_dependency_cycle_rejected_at_configuration_load(self):
        (self.folder/'config').mkdir()
        (self.folder/'config/app.json').write_text(json.dumps(self.app),encoding='utf-8')
        self.workflows[0]['dependencies'] = [dict(workflow='website_publisher')]
        (self.folder/'config/workflows.json').write_text(json.dumps(self.workflows),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'cycle'):
            load_config(self.folder)

    def test_background_thread_clean_shutdown(self):
        self.controller.start()
        self.assertTrue(self.controller.shutdown())
        self.assertFalse(self.controller.thread.is_alive())

    def test_instance_lock_blocks_second_app(self):
        first = InstanceLock(self.folder)
        try:
            with self.assertRaises(RuntimeError):
                InstanceLock(self.folder)
        finally:
            first.close()

    def test_readonly_source_discovery_fixture(self):
        source = self.folder/'source'
        package = source/'weekly_consensus_rankings'
        package.mkdir(parents=True)
        (package/'__init__.py').write_text('',encoding='utf-8')
        (package/'public_library.py').write_text('def active(*args, **kwargs):\n raise ValueError("Missing authoritative receipt")\n',encoding='utf-8')
        # The existence of a CSV must never be enough for a verified publication.
        (package/'consensus_rankings.csv').write_text('some,csv\n',encoding='utf-8')
        app = dict(self.app,source_project=str(source),source_interpreter=sys.executable)
        result = InspectionAdapter(app).inspect('consensus_rankings', self.parameters)
        self.assertFalse(result['verified'])
        self.assertIn('Missing authoritative receipt', result['issues'])
        self.assertEqual(result['execution']['exit_code'],0)

    def test_readonly_probe_denies_write_and_network(self):
        source = self.folder/'source'
        package = source/'weekly_consensus_rankings'
        package.mkdir(parents=True)
        (package/'__init__.py').write_text('',encoding='utf-8')
        sentinel = source/'must_not_exist.txt'
        (package/'public_library.py').write_text('from pathlib import Path\ndef active(*args, **kwargs):\n Path('+repr(str(sentinel))+').write_text("bad")\n',encoding='utf-8')
        app = dict(self.app,source_project=str(source),source_interpreter=sys.executable)
        result = InspectionAdapter(app).inspect('consensus_rankings',self.parameters)
        self.assertFalse(sentinel.exists())
        self.assertFalse(result['verified'])
        self.assertIn('blocked',str(result['issues']))
        (package/'public_library.py').write_text('import socket\ndef active(*args, **kwargs):\n socket.socket()\n',encoding='utf-8')
        result = InspectionAdapter(app).inspect('consensus_rankings',self.parameters)
        self.assertIn('socket.',str(result['issues']))

    def test_production_plans_validate_paths_and_phases_offline(self):
        source = self.folder/'source'
        (source/'weekly_injury_reports').mkdir(parents=True)
        (source/'weekly_injury_reports/weekly_report.py').write_text('',encoding='utf-8')
        adapter = ProductionAdapter(dict(self.app,source_project=str(source),source_interpreter=sys.executable),self.workflows)
        with self.assertRaises(ValueError):
            adapter.plan('injury_reports','render',self.parameters)
        plan = adapter.plan('injury_reports','historical',dict(self.parameters,phase='SATURDAY'))
        self.assertFalse(plan['enabled'])
        self.assertIn('--historical',plan['arguments'])
        self.assertEqual(plan['cwd'],str(source.resolve()))


class GuiTest(FoundationFixture, unittest.TestCase):
    def test_startup_tv_click_dashboard_and_resize(self):
        root = tk.Tk()
        app = Application(root,self.app,self.workflows,self.controller,self.store)
        try:
            root.update()
            app.render(force=True)
            self.assertEqual(root.title(),'Mini HQ')
            self.assertEqual(len(app.worker_tree.get_children()) if app.dashboard else 0,0)
            fit = fit_image(app.renderer.original.size,(app.canvas.winfo_width(),app.canvas.winfo_height()))
            box = tv_box(self.app,app.renderer.original.size)
            x,y = round(fit.x+(box[0]+box[2])/2*fit.scale_x),round(fit.y+(box[1]+box[3])/2*fit.scale_y)
            app.canvas.event_generate('<Button-1>',x=x,y=y)
            wait_for(root,lambda:app.activity_center is not None)
            self.assertTrue(app.activity_center.window.winfo_exists())
            app.open_dashboard()
            wait_for(root,lambda:len(app.worker_tree.get_children())==6)
            self.assertEqual(len(app.worker_tree.get_children()),6)
            run = self.controller.submit('consensus_rankings','demo',self.parameters)
            self.finish()
            app.mode.set('demo')
            app.refresh_dashboard()
            wait_for(root,lambda:app.worker_tree.item('consensus_rankings')['values'][1]=='SUCCESS')
            self.assertEqual(app.worker_tree.item('consensus_rankings')['values'][1],'SUCCESS')
            self.assertEqual(app.run_tree.item(str(run))['values'][3],'SUCCESS')
            app.run_tree.selection_set(str(run))
            app._select_run()
            root.geometry('1200x700')
            root.update()
            app.render(force=True)
            self.assertGreater(app.canvas.winfo_width(),600)
            app.open_settings()
            root.update()
            self.assertTrue(app.settings.winfo_exists())
        finally:
            app.close()

    def test_dashboard_retains_last_verified_output_after_missing_period(self):
        root = tk.Tk()
        app = Application(root,self.app,self.workflows,self.controller,self.store)
        try:
            app.open_dashboard()
            self.controller.inspector.inspect = lambda *a: dict(inspection_complete=True,verified=True,
                summary='Verified fixture v001',inspected_at='2026-10-21T20:00:00+00:00',version='v001')
            self.controller.submit('consensus_rankings','read_only',dict(season=2026,week=6))
            self.finish()
            self.controller.inspector.inspect = lambda *a: dict(inspection_complete=True,verified=False,summary='Missing Week 7')
            self.controller.submit('consensus_rankings','read_only',self.parameters)
            self.finish()
            app.refresh_dashboard()
            wait_for(root,lambda:'Missing Week 7' in app.verified.get('1.0','end'))
            text = app.verified.get('1.0','end')
            self.assertIn('Missing Week 7',text)
            self.assertIn('v001',text)
            self.assertIn('last_authenticated_output',text)
        finally:
            app.close()


if __name__ == '__main__':
    unittest.main()
