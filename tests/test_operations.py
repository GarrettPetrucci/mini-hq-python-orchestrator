import hashlib
import json
import sqlite3
import tempfile
import tkinter as tk
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch

from mini_hq.config import ROOT,load_config,load_operations,operation_period
from mini_hq.controller import Controller
from mini_hq.store import Store
from mini_hq.monitoring import operation_rows,progress_percent,progress_label,tv_model,next_schedule,dependency_status,freshness,evidence_for
from ui_helpers import wait_for
from mini_hq.scene import RoomRenderer,configured_box,hotspot_hit,fit_image
from mini_hq.gui import Application

TEMP=ROOT/'tests/.tmp'
TEMP.mkdir(exist_ok=True)


class Fixture:
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=TEMP)
        self.folder=Path(self.temp.name)
        self.app,self.workflows=load_config()
        self.operations=load_operations()
        self.registry={op['id']:op for op in self.operations}
        self.store=Store(self.folder,self.workflows,self.operations)
        self.controller=Controller(self.store,self.app,self.workflows,demo_step_seconds=0,operations=self.operations)
        self.parameters=dict(season=2026,week=7)

    def tearDown(self):
        self.controller.shutdown()
        self.store.close()
        self.temp.cleanup()

    def tick(self,count=15):
        for _ in range(count):
            self.controller.tick()

    def evidence(self,identifier,verified=True,phase=None,week=7,**extra):
        result=dict(verified=verified,season=2026,week=week,phase=phase,publications=[],**extra)
        self.store.execute('INSERT OR REPLACE INTO operation_inspections VALUES(?,?,?,?,?,?,?)',
            (identifier,2026,week,phase or '',None,'2026-10-21T20:00:00+00:00',json.dumps(result)))
        return result


class OperationTests(Fixture,unittest.TestCase):
    def test_all_14_mappings_and_assignments(self):
        self.assertEqual([op['option'] for op in self.operations],list(range(1,15)))
        self.assertEqual(len(self.registry),14)
        self.assertEqual(self.registry['refresh_player_profiles']['employee'],'Weekly Data employee')
        self.assertEqual(self.registry['sync_den_website']['department'],'website_publisher')
        self.assertEqual([op['option'] for op in self.operations if op['production_enabled']],[1])
        self.assertTrue(all(not op['schedule']['enabled'] for op in self.operations))

    def test_completed_week_and_week_one_semantics(self):
        self.assertIsNone(operation_period(self.operations[1],self.parameters)['execution_week'])
        self.assertEqual(operation_period(self.operations[0],self.parameters)['execution_week'],6)
        self.assertEqual(operation_period(self.operations[6],self.parameters)['execution_week'],6)
        self.assertEqual(operation_period(self.operations[11],self.parameters)['execution_week'],7)
        week1=dict(season=2026,week=1)
        self.assertIsNone(operation_period(self.operations[0],week1)['execution_week'])
        self.assertEqual(operation_period(self.operations[6],week1)['execution_week'],1)
        self.assertTrue(operation_period(self.operations[6],week1)['week_one_legacy_fallback'])

    def test_policy_targets_and_only_explicit_dependencies(self):
        self.assertEqual([op['refresh_policy']['target_hours'] for op in self.operations[:3]],[12,24,24])
        edges=[(dep['operation'],op['id']) for op in self.operations for dep in op['dependencies'] if dep.get('operation')]
        self.assertEqual(edges,[('refresh_injury_data','prepare_injury_stories'),('refresh_rankings_sources','build_consensus_rankings')])
        self.assertTrue(all(not op['refresh_policy']['automatically_refresh'] for op in self.operations))

    def test_same_department_operations_run_independently(self):
        intake=self.controller.submit('refresh_injury_data','demo',dict(self.parameters,outcome='failure'))
        visual=self.controller.submit('render_afc_west_injuries','demo',self.parameters)
        self.tick()
        self.assertEqual(self.store.run(intake)['state'],'FAILED')
        self.assertEqual(self.store.run(visual)['state'],'SUCCESS')
        self.assertEqual(self.store.run(intake)['workflow'],self.store.run(visual)['workflow'])
        self.assertNotEqual(self.store.run(intake)['operation_id'],self.store.run(visual)['operation_id'])

    def test_operation_duplicate_prevention(self):
        run=self.controller.submit('build_best_team','demo',self.parameters)
        self.assertEqual(run,self.controller.submit('build_best_team','demo',self.parameters))
        with self.assertRaises(ValueError):
            self.controller.submit('build_best_team','demo',dict(self.parameters,week=8))

    def test_operation_dependency_wait_and_failure(self):
        parent=self.controller.submit('build_consensus_rankings','demo',dict(self.parameters,dependency_outcome='failure'))
        self.assertEqual(self.store.run(parent)['state'],'WAITING_FOR_DEPENDENCY')
        child=self.store.run(self.store.run(parent)['dependency_id'])
        self.assertEqual(child['operation_id'],'refresh_rankings_sources')
        self.tick(30)
        self.assertEqual(self.store.run(parent)['state'],'FAILED')

    def test_operation_dependency_matches_demo_phase(self):
        parent=self.controller.submit('prepare_injury_stories','demo',dict(self.parameters,phase='SATURDAY'))
        child=self.store.run(self.store.run(parent)['dependency_id'])
        self.assertEqual(json.loads(child['parameters'])['phase'],'SATURDAY')
        self.tick(30)
        self.assertEqual(self.store.run(parent)['state'],'SUCCESS')

    def test_readonly_unknown_progress_no_fake_percent(self):
        run=self.controller.submit('build_best_team','read_only',self.parameters)
        self.controller.tick()
        active=self.store.run(run)
        self.assertIsNone(progress_percent(active))
        self.assertEqual(progress_label(active),'Indeterminate')
        model=tv_model(self.store,self.operations)
        self.assertTrue(model['entries'][0]['indeterminate'])
        self.assertIsNone(model['entries'][0]['percent'])

    def test_measured_units_and_invalid_values(self):
        run=self.controller.submit('build_best_team','read_only',self.parameters)
        self.controller.tick()
        self.controller.record_progress(run,'Checking files',completed=2,total=8)
        self.assertEqual(progress_percent(self.store.run(run)),25)
        with self.assertRaises(ValueError):
            self.controller.record_progress(run,'Bad',completed=8,total=2)
        self.controller.record_progress(run,'Unknown duration')
        self.assertIsNone(progress_percent(self.store.run(run)))

    def test_tv_multiple_operations_and_pagination(self):
        now=datetime(2026,11,1,18,tzinfo=timezone.utc)
        ids=[]
        for option in (1,1,1,11,3):
            op=self.operations[option-1]
            ids.append(self.store.execute('INSERT INTO runs(workflow,operation_id,mode,state,parameters,created_at,updated_at,ended_at,result,message) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (op['department'],op['id'],'real','SUCCESS',json.dumps(dict(season=2026,week=8)),now.isoformat(),now.isoformat(),now.isoformat(),json.dumps(dict(launcher='subprocess',exit_code=0,execution_state='completed')),'TV fixture')))
        slides=[tv_model(self.store,self.operations,page,now=now) for page in range(4)]
        self.assertEqual(slides[0]['kind'],'overview')
        self.assertEqual(slides[0]['line'],'24h: 5 complete')
        self.assertEqual([s['primary_run_id'] for s in slides],[None,ids[4],ids[3],ids[2]])
        self.assertTrue(all(s['pages']==4 for s in slides))
        self.assertEqual(tv_model(self.store,self.operations,4,now=now),slides[0])
        self.assertEqual(len(self.store.rows('SELECT * FROM runs')),5)

    def test_demo_percent_tracks_simulated_stages(self):
        run=self.controller.submit('build_best_team','demo',self.parameters)
        self.controller.tick(); self.controller.tick()
        record=self.store.run(run)
        self.assertEqual(record['completed_units'],1)
        self.assertEqual(progress_percent(record),25)
        self.assertIn('simulated',progress_label(record))

    def test_unknown_history_and_no_schedules_invented(self):
        rows=operation_rows(self.store,self.operations,self.parameters)
        self.assertEqual(len(rows),14)
        self.assertTrue(all(r['last_attempt']=='Unknown' and r['last_verified_execution']=='Unknown' for r in rows))
        self.assertTrue(all(r['next_execution']=='Not Configured (disabled)' for r in rows))
        self.assertTrue(all(r['freshness']=='Unknown' for r in rows))

    def test_inspection_and_demo_never_become_execution(self):
        self.controller.inspector.inspect=lambda *a:dict(inspection_complete=True,verified=True,execution_verified=False,summary='Saved output verified')
        self.controller.submit('build_best_team','read_only',self.parameters)
        self.controller.submit('render_best_team','demo',self.parameters)
        self.tick()
        rows=operation_rows(self.store,self.operations,self.parameters)
        self.assertTrue(all(r['last_verified_execution']=='Unknown' for r in rows))
        self.assertIn('Inspection',rows[6]['last_attempt'])
        self.assertEqual(rows[7]['last_attempt'],'Unknown')

    def test_period_and_phase_evidence_cannot_leak(self):
        self.evidence('refresh_injury_data',phase='WEDNESDAY')
        op=self.registry['prepare_injury_stories']
        self.assertIn('Valid saved',dependency_status(self.store,op,self.registry,dict(self.parameters,phase='WEDNESDAY')))
        self.assertIn('Unknown',dependency_status(self.store,op,self.registry,dict(self.parameters,phase='SATURDAY')))
        self.assertIsNone(evidence_for(self.store,self.registry['refresh_injury_data'],dict(season=2026,week=8)))

    def test_profile_master_evidence_is_season_wide(self):
        self.evidence('refresh_player_profiles',week=6)
        self.assertTrue(evidence_for(self.store,self.registry['refresh_player_profiles'],self.parameters)['verified'])
        self.assertIsNone(evidence_for(self.store,self.registry['refresh_player_profiles'],dict(season=2025,week=7)))

    def test_injury_phase_filter_does_not_hide_unrelated_operations(self):
        run=self.controller.submit('build_best_team','demo',dict(self.parameters,phase='WEDNESDAY'))
        self.assertNotIn('phase',json.loads(self.store.run(run)['parameters']))
        rows=operation_rows(self.store,self.operations,dict(self.parameters,phase='SATURDAY'),mode='demo')
        self.assertIn('DEMO',rows[6]['last_attempt'])
        self.evidence('build_consensus_rankings')
        self.assertTrue(evidence_for(self.store,self.registry['build_consensus_rankings'],dict(self.parameters,phase='SATURDAY'))['verified'])

    def test_wrong_period_inspection_is_rejected_before_caching(self):
        run=self.controller.submit('refresh_injury_data','read_only',self.parameters)
        with self.assertRaises(ValueError):
            self.store.save_inspection(self.store.run(run),dict(season=2026,week=8,verified=True))
        self.assertEqual(self.store.rows('SELECT * FROM operation_inspections'),[])

    def test_demo_view_does_not_adopt_real_website_evidence(self):
        self.evidence('sync_den_website',website_tracking=dict(local_synchronized='Verified local'))
        row=operation_rows(self.store,self.operations,self.parameters,mode='demo')[13]
        self.assertIsNone(row['evidence'])
        self.assertNotIn('Verified local',row['website'])

    def test_interruption_recovery_preserves_operation_identity(self):
        run=self.controller.submit('build_best_team','demo',self.parameters)
        self.controller.tick()
        recovered=Controller(self.store,self.app,self.workflows,operations=self.operations)
        self.assertEqual(self.store.run(run)['state'],'FAILED')
        self.assertEqual(self.store.run(run)['operation_id'],'build_best_team')
        self.assertIn('Interrupted',self.store.run(run)['message'])

    def test_intake_without_phase_never_satisfies_phase_dependency(self):
        self.evidence('refresh_injury_data',phase=None)
        op=self.registry['prepare_injury_stories']
        self.assertIn('phase',dependency_status(self.store,op,self.registry,self.parameters))

    def test_published_rankings_do_not_satisfy_refresh_dependency(self):
        self.evidence('build_consensus_rankings',verified=True)
        self.evidence('refresh_rankings_sources',verified=False)
        status=dependency_status(self.store,self.registry['build_consensus_rankings'],self.registry,self.parameters)
        self.assertIn('Missing / invalid',status)

    def test_freshness_uses_authenticated_date_not_inspection_timestamp(self):
        op=self.registry['refresh_weekly_data']
        now=datetime(2026,10,21,22,tzinfo=timezone.utc)
        evidence=dict(verified=True,inspected_at=now.isoformat(),publications=[dict(authenticated=True,published_at=(now-timedelta(hours=13)).isoformat())])
        self.assertIn('Beyond target',freshness(op,evidence,now))
        self.assertIn('game availability',freshness(op,evidence,now))
        self.assertIn('Unknown',freshness(op,dict(verified=True,publications=[]),now))
        self.assertEqual(freshness(op,dict(verified=False,publications=evidence['publications']),now),'Unknown')

    def test_website_local_sync_never_implies_deployment(self):
        stages=dict(producer_authenticated='Verified',sync_approved='Approved exact fingerprint',local_synchronized='Verified local',
                    deployment_requested='Unknown',deployment_verified='Unknown')
        self.evidence('sync_den_website',website_tracking=stages)
        row=operation_rows(self.store,self.operations,self.parameters)[13]
        self.assertIn('3: Verified local',row['website'])
        self.assertIn('5: Unknown',row['website'])
        self.assertEqual(row['last_verified_execution'],'Unknown')

    def test_operation_schedules_independent_and_disabled_real(self):
        now=datetime(2026,10,21,12,tzinfo=timezone.utc)
        config=dict(enabled=True,mode='demo',interval_minutes=60,weekdays=list(range(7)))
        self.controller.save_schedule('build_best_team',config,now)
        self.controller.scheduling_tick(now+timedelta(hours=1))
        self.assertEqual(len(self.store.recent()),1)
        self.assertEqual(self.store.recent()[0]['operation_id'],'build_best_team')
        row=next(r for r in self.store.rows('SELECT * FROM operation_schedules') if r['operation_id']=='render_best_team')
        self.assertFalse(json.loads(row['config'])['enabled'])
        with self.assertRaises(PermissionError):
            self.controller.save_schedule('build_best_team',dict(config,mode='real'))
        with self.assertRaises(PermissionError):
            self.controller.submit('build_best_team','real',self.parameters)

    def test_next_schedule_respects_eastern_weekdays_and_no_catchup(self):
        now=datetime(2026,10,21,23,tzinfo=timezone.utc) # Wednesday ET
        schedule=dict(last_checked=(now-timedelta(days=2)).isoformat(),config=json.dumps(dict(enabled=True,mode='read_only',interval_minutes=60,weekdays=[5])))
        label,due=next_schedule(schedule,now)
        self.assertEqual(label,'read_only')
        self.assertGreater(due,now)
        self.assertEqual(due.astimezone(__import__('zoneinfo').ZoneInfo('America/New_York')).weekday(),5)

    def test_artwork_hotspots_and_nameplate_resize(self):
        for viewport in ((600,315),(1200,665),(900,900)):
            fit=fit_image((1672,941),viewport)
            for key in ('tv_screen','postit_board'):
                box=configured_box(self.app,key,(fit.width,fit.height))
                self.assertTrue(hotspot_hit(self.app,key,(1672,941),viewport,fit.x+(box[0]+box[2])/2,fit.y+(box[1]+box[3])/2))
                self.assertFalse(hotspot_hit(self.app,key,(1672,941),viewport,0,0))
        renderer=RoomRenderer(ROOT,self.app)
        before=hashlib.sha256((ROOT/'assets/room_blank.png').read_bytes()).hexdigest()
        model=dict(header='MINI HQ',entries=[dict(label='#1 Weekly data',state='RUNNING',mode='SCAN',percent=None,indeterminate=True,stage='Checking saved inputs')])
        first=renderer.render((1200,700),model,period=self.parameters,animation_frame=0)
        second=renderer.render((1200,700),model,period=self.parameters,animation_frame=4)
        self.assertNotEqual(first.tobytes(),second.tobytes())
        self.assertEqual(before,hashlib.sha256((ROOT/'assets/room_blank.png').read_bytes()).hexdigest())
        third=renderer.render((1200,700),model,period=dict(self.parameters,week=8))
        self.assertNotEqual(first.tobytes(),third.tobytes())

    def test_migration_backups_and_preserves_unattributed_history(self):
        legacy=self.folder/'legacy'
        legacy.mkdir()
        db=sqlite3.connect(legacy/'mini_hq.sqlite3')
        db.executescript('''CREATE TABLE runs(id INTEGER PRIMARY KEY,workflow TEXT,mode TEXT,state TEXT,parameters TEXT,
            created_at TEXT,updated_at TEXT,ended_at TEXT,progress INTEGER DEFAULT 0,message TEXT,error TEXT,result TEXT,
            approval TEXT DEFAULT 'none',parent_id INTEGER,dependency_id INTEGER,log_path TEXT DEFAULT '');
            CREATE TABLE events(id INTEGER PRIMARY KEY,run_id INTEGER,workflow TEXT,mode TEXT,state TEXT,timestamp TEXT,level TEXT,message TEXT,data TEXT);
            CREATE TABLE schedules(workflow TEXT PRIMARY KEY,config TEXT,last_checked TEXT);
            CREATE UNIQUE INDEX one_active ON runs(workflow,mode) WHERE state IN ('QUEUED','RUNNING');''')
        db.execute('INSERT INTO runs(id,workflow,mode,state,parameters,created_at,updated_at,progress,message) VALUES(?,?,?,?,?,?,?,?,?)',
            (91,'consensus_rankings','demo','SUCCESS',json.dumps(self.parameters),'2026-10-20T12:00:00+00:00','2026-10-20T12:00:00+00:00',100,'Legacy completed'))
        db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?)',(7,91,'consensus_rankings','demo','SUCCESS','2026-10-20','INFO','Original event','{}'))
        db.execute('INSERT INTO schedules VALUES(?,?,?)',('consensus_rankings',json.dumps(dict(enabled=False,mode='read_only',interval_minutes=89,weekdays=[2])),'2026-10-20T12:00:00+00:00'))
        db.commit(); db.close()
        migrated=Store(legacy,self.workflows,self.operations)
        try:
            self.assertIsNone(migrated.run(91)['operation_id'])
            self.assertEqual(migrated.run(91)['message'],'Legacy completed')
            self.assertEqual(migrated.rows('SELECT message FROM events WHERE id=7')[0]['message'],'Original event')
            self.assertEqual(json.loads(migrated.rows("SELECT config FROM schedules WHERE workflow='consensus_rankings'")[0]['config'])['interval_minutes'],89)
            self.assertEqual(len(migrated.rows('SELECT * FROM operations')),14)
            self.assertEqual(len(list(legacy.glob('pre_phase2_*.sqlite3'))),1)
            self.assertEqual(migrated.rows('PRAGMA integrity_check')[0]['integrity_check'],'ok')
        finally:
            migrated.close()


class OperationGuiTests(Fixture,unittest.TestCase):
    def test_postit_click_all_rows_workspace_and_period_refresh(self):
        root=tk.Tk()
        app=Application(root,self.app,self.workflows,self.controller,self.store)
        try:
            root.update()
            fit=fit_image((1672,941),(app.canvas.winfo_width(),app.canvas.winfo_height()))
            box=configured_box(self.app,'postit_board',(fit.width,fit.height))
            app.canvas.event_generate('<Button-1>',x=round(fit.x+(box[0]+box[2])/2),y=round(fit.y+(box[1]+box[3])/2))
            wait_for(root,lambda:app.operations_board is not None and len(app.operations_board.rows)==14)
            root.update()
            board=app.operations_board
            self.assertTrue(board.window.winfo_exists())
            self.assertEqual(len(board.tree.get_children()),14)
            board.choose('sync_den_website');board=board.open_details()
            wait_for(root,lambda:board.payload is not None and board.payload['selected']['operation']['option']==14)
            board.show_advanced()
            website=json.dumps(board.website.content)
            self.assertIn('5. Public deployment independently verified',website)
            self.assertIn('Unknown',website)
            self.assertEqual([board.tabs.tab(tab,'text') for tab in board.tabs.tabs()],
                             ['Context & timestamps','Schedule','Dependencies','Website Lifecycle','Raw evidence'])
            self.app['week']=8
            app.render(force=True)
            board.refresh()
            self.assertEqual(board.parameters()['week'],8)
            board.mode.set('real');board.refresh()
            wait_for(root,lambda:len(board.rows)==14 and all('DISABLED' in board.rows[op['id']]['status'] for op in self.operations if op['option']!=1))
            self.assertTrue(all('DISABLED' in board.rows[op['id']]['status'] for op in self.operations if op['option']!=1))
            board.choose('refresh_weekly_data')
            self.assertNotIn('disabled',board.run_now.state())
        finally:
            app.close()
