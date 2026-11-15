"""Streamed process doubles and disposable history; never execute a producer."""
from contextlib import ExitStack
from datetime import datetime,timedelta,timezone
import io,json,queue,threading,time
from types import SimpleNamespace,MethodType
from unittest.mock import Mock,patch
import tkinter as tk

from test_operations_board import BoardFixture
from mini_hq.subprocess_adapter import OperationAdapter
from mini_hq.department_catalog import PENDING_ID,display_number
from mini_hq.operation_runner import EVIDENCE_PREFIX
from mini_hq.board_runtime import runtime_cells
from mini_hq.activity_ui import PresentationReader
from mini_hq.operations_ui import OperationsBoard
from mini_hq.gui import Application

VISUALS={'3001':'build_consensus_rankings','3002':PENDING_ID,
         '3003':'render_afc_west_injuries','3004':'render_all_team_injuries'}


class Stream:
    def __init__(self):self.queue=queue.Queue()
    def read1(self,size):return self.queue.get(timeout=10)
    def close(self):pass
    def put(self,raw):self.queue.put(raw)


class LivePipelineTests(BoardFixture):
    def setUp(self):
        super().setUp()
        self.now=datetime.now(timezone.utc);self.controller.clock=lambda:self.now
        self.app.update(season=2026,week=9,display_period_mode='manual')
        interpreter=self.directory/'fixture.exe';interpreter.write_bytes(b'fixture')
        self.app['source_interpreter']=str(interpreter)
        self.controller.launcher=OperationAdapter(self.app,self.directory/'state')
        self.controller.launcher.busy=Mock(return_value=False)
        self.stdout=Stream();self.closed=threading.Event();self.code=0
        self.process=SimpleNamespace(pid=123,stdout=self.stdout,stderr=io.BytesIO(),wait=self.wait_process)
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.spawn=self.stack.enter_context(patch('mini_hq.subprocess_adapter.subprocess.Popen',return_value=self.process))
        self.stack.enter_context(patch('mini_hq.subprocess_adapter.datetime',SimpleNamespace(now=lambda *a:self.now)))
        self.run_id=None;self.states={}
        self.addCleanup(self.release)

    def wait_process(self):
        if not self.closed.wait(10):raise TimeoutError('Fixture process was not finished')
        return self.code

    def release(self):
        self.stdout.put(b'');self.closed.set()

    def tearDown(self):
        self.release()
        super().tearDown()

    def wait(self,condition):
        deadline=time.monotonic()+4
        while not condition():
            if time.monotonic()>deadline:self.fail('Timed out waiting for simulated output')
            time.sleep(.005)

    def start(self,number='3003',mode='full'):
        self.selected_number=number
        params=dict(season=2026,week=9,phase='ON_DEMAND',production_confirmed=True)
        self.run_id=self.controller.submit_visual(VISUALS[number],mode,params)
        run=self.store.run(self.run_id);self.parameters=json.loads(run['parameters'])
        self.controller._advance_operation(run,self.parameters)
        self.wait(lambda:bool(self.store.rows("SELECT id FROM events WHERE run_id=? AND json_extract(data,'$.pid')=123",(self.run_id,))))

    def events(self):
        return [json.loads(r['data'])['producer_step'] for r in self.store.rows(
            "SELECT data FROM events WHERE run_id=? AND json_extract(data,'$.producer_step') IS NOT NULL ORDER BY id",(self.run_id,))]

    def emit(self,number,state,label=None):
        self.now+=timedelta(seconds=1)
        self.stdout.put(f'[{number}] {label or number+" fixture"} [{state}]\n'.encode())
        self.wait(lambda:any(s['number']==number and s['state']==state for s in self.events()))
        if number.startswith('200'):
            if state=='RUNNING':
                target=self.parameters['week']
                self.states[number]=dict(number=number,season=2026,week=target,
                    phase='ON_DEMAND' if number in ('2004','2005') else None,
                    started_at=self.now.isoformat(),state=state)
            else:self.states[number].update(state=state,finished_at=self.now.isoformat(),inputs={'generation':'fixture'})

    def finish(self,code=0,reused=None):
        self.code=code
        evidence=dict(steps=list(self.states.values()),reused=reused or [])
        self.stdout.put((EVIDENCE_PREFIX+json.dumps(evidence)+'\n').encode());self.stdout.put(b'');self.closed.set()
        self.controller.production_jobs[self.run_id].result(timeout=4)
        self.controller._advance_operation(self.store.run(self.run_id),self.parameters)

    def row(self,number,**kw):
        payload=self.payload(now=self.now,parameters=dict(season=2026,week=9),**kw)
        identifier=VISUALS.get(number) or next(op['id'] for op in self.operations if display_number(op)==number)
        return next(r for r in payload['rows'] if r['operation_id']==identifier)

    def test_actual_data_and_selected_chart_are_live_before_child_finishes(self):
        self.start('3002');parent_start=self.store.run(self.run_id)['started_at']
        self.emit('2001','RUNNING','Refresh weekly data')
        row=self.row('2001');self.assertTrue(row['table']['status'].startswith('Running\n'))
        self.assertEqual(row['current']['stage'],'Refresh weekly data');self.assertIsNone(row['current']['percent'])
        self.assertEqual(row['current']['reporting_week'],9);self.assertEqual(row['current']['completed_game_week'],8)
        self.now+=timedelta(seconds=5);row=self.row('2001')
        self.assertEqual(runtime_cells(row['table']),('00:00:05','—'))
        self.assertEqual(runtime_cells(row['table'],1)[0],'00:00:06')
        self.assertEqual(len(self.store.rows('SELECT id FROM runs')),1)
        self.emit('2001','OK');self.emit('3002','RUNNING','Generate weekly charts')
        self.assertEqual(self.row('2001')['table']['status'],'Completed')
        self.assertTrue(self.row('3002')['table']['status'].startswith('Running\n'))
        self.assertNotIn('Running',self.row('3003')['table']['status'])
        self.assertIsNone(self.row('3003')['current'])
        self.assertEqual(self.store.run(self.run_id)['started_at'],parent_start)
        self.emit('3002','OK');self.finish()
        self.assertEqual(self.row('3002')['table']['status'],'Completed')
        self.assertFalse(self.row('3002')['table']['runtime_live'])
        self.assertEqual(len(self.store.rows('SELECT id FROM runs')),2)

    def test_all_markers_have_own_phase_period_timing_and_no_duplicate_history(self):
        self.start()
        for number in ('2001','2003','2004','2005','3003'):
            self.emit(number,'RUNNING');self.assertIn('Running',self.row(number)['table']['status'])
            self.now+=timedelta(seconds=2)
            if number.startswith('200'):self.assertEqual(self.row(number)['table']['run_time_seconds'],2)
            else:self.assertGreaterEqual(self.row(number)['table']['run_time_seconds'],2)
            self.emit(number,'OK')
            if number.startswith('200'):self.assertEqual(self.row(number)['table']['status'],'Completed')
        self.assertEqual(len(self.store.rows('SELECT id FROM runs')),1)
        events=self.events()
        for step in events:
            self.assertEqual(step['week'],9)
            self.assertEqual(step['phase'],'ON_DEMAND' if step['number'] in ('2004','2005','3003','3004') else None)
        self.finish();self.assertEqual(len(self.store.rows('SELECT id FROM runs')),5)
        before=self.store.rows('SELECT * FROM runs')
        for number in ('2001','2003','2004','2005'):
            self.assertEqual(self.row(number)['table']['status'],'Completed')
            self.assertNotIn('live_pipeline_step',self.row(number))
        for number in VISUALS:self.assertEqual(len(self.row(number)['visual_records']),1 if number=='3003' else 0)
        self.controller._record_manual_upstream(self.store.run(self.run_id),json.loads(self.store.run(self.run_id)['result']))
        self.assertEqual(self.store.rows('SELECT * FROM runs'),before)
        self.spawn.assert_called_once()

    def test_explicit_failure_is_live_then_counted_once_with_no_downstream_running(self):
        self.start();self.emit('2003','RUNNING');self.emit('2003','FAILED')
        self.assertEqual(self.row('2003')['table']['status'],'Failed')
        self.assertNotIn('Running',self.row('3001')['table']['status'])
        self.finish(1)
        self.assertEqual(self.row('2003')['table']['status'],'Failed')
        rows=self.store.rows("SELECT * FROM runs WHERE operation_id='refresh_rankings_sources'")
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['state'],'FAILED')

    def test_failed_selected_visual_keeps_completed_data_and_no_sibling(self):
        self.start();self.emit('2005','RUNNING');self.emit('2005','OK')
        self.emit('3003','RUNNING');self.emit('3003','FAILED')
        self.assertIn('Running',self.row('3003')['table']['status'])
        self.assertEqual(self.row('2005')['table']['status'],'Completed')
        self.assertNotIn('Running',self.row('3004')['table']['status'])
        self.assertEqual(self.row('3004')['visual_records'],[])
        self.finish(1)
        self.assertEqual(self.row('3003')['table']['status'],'Failed')
        self.assertEqual(self.row('3004')['visual_records'],[])

    def test_reused_prerequisites_stay_at_previous_execution_and_do_not_increment(self):
        # Existing fixture evidence; this helper does not launch a producer.
        ids=[]
        for number in ('2001','2003','2004','2005'):
            op=next(op for op in self.operations if display_number(op)==number)
            params=dict(season=2026,week=9,phase='ON_DEMAND' if number in ('2004','2005') else None)
            run_id=self.store.enqueue_operation(op,params,'fixture:'+number,'manual');ids.append(run_id)
            self.store.execute('UPDATE runs SET started_at=? WHERE id=?',((self.now-timedelta(hours=1)).isoformat(),run_id))
            self.store.transition(run_id,'SUCCESS','Existing fixture success',result=dict(launcher='subprocess',exit_code=0,execution_state='completed'))
        before={n:self.row(n)['table']['last_sort'] for n in ('2001','2003','2004','2005')}
        self.start()
        for number,run_id in zip(('2001','2003','2004','2005'),ids):
            self.stdout.put(f'[{number}] Reusing successful run #{run_id} (completed less than 12 hours ago).\n'.encode())
        self.emit('3003','RUNNING')
        for number in before:
            self.assertEqual(self.row(number)['table']['last_sort'],before[number])
            self.assertNotIn('Running',self.row(number)['table']['status'])
        self.emit('3003','OK');self.finish(reused=[dict(number=n,run_id=i) for n,i in zip(before,ids)])
        self.assertEqual(len(self.store.rows('SELECT id FROM runs')),5)
        self.assertEqual([s['number'] for s in self.events()],['3003','3003'])

    def test_incremental_utf8_split_and_repeated_marker_keep_original_start(self):
        self.start();line='[3003] Créer visuals [RUNNING]\n'.encode()
        split=line.index('é'.encode())+1
        self.stdout.put(line[:split]);self.stdout.put(line[split:])
        self.wait(lambda:bool(self.events()));start=self.events()[0]['started_at']
        self.now+=timedelta(seconds=3);self.stdout.put(line)
        self.wait(lambda:len(self.events())==2)
        self.assertEqual(self.events()[-1]['started_at'],start)
        self.assertGreaterEqual(self.row('3003')['table']['run_time_seconds'],3)
        self.emit('3003','OK');self.finish()
        self.assertEqual(len(self.row('3003')['visual_records']),1)

    def test_actual_output_stage_updates_through_same_callback_without_new_timer(self):
        self.start();self.emit('2003','RUNNING','Collect rankings')
        time.sleep(1.05)
        self.stdout.put(b'Collecting Draft Sharks: 2026 Week 9\n')
        self.wait(lambda:self.events()[-1]['stage'].startswith('Collecting Draft'))
        self.assertIn('Collecting Draft',self.row('2003')['table']['status'])
        self.assertIsNone(self.row('2003')['current']['percent'])
        self.emit('2003','OK');self.finish()

    def test_ended_parent_and_unobserved_owner_never_have_confirmed_running_clock(self):
        self.start();self.emit('2001','RUNNING');self.emit('3003','RUNNING')
        for number in ('2001','3003'):
            table=self.row(number,observed=False)['table']
            self.assertIn('unconfirmed',table['status']);self.assertFalse(table['runtime_live'])
            self.assertIsNone(table['run_time_seconds'])
        self.finish(1)
        for number in ('2001','3003'):
            table=self.row(number)['table'];self.assertNotIn('Running',table['status'])
            self.assertFalse(table['runtime_live'])

    def test_visual_only_observes_progress_without_upstream_accounting(self):
        self.start(mode='visual');self.stdout.put(b'[3003] Visual only [RUNNING]\n')
        self.wait(lambda:'RUNNING' in next((self.directory/'state/logs').glob('*.stdout.log')).read_text(encoding='utf-8'))
        self.wait(lambda:len(self.events())==1)
        self.assertEqual(self.events()[0]['number'],'3003')
        self.stdout.put(b'[3003] Visual only [OK]\n');self.finish()
        self.assertEqual(len(self.store.rows('SELECT id FROM runs')),1)
        self.assertIsNotNone(self.row('3003')['table']['run_time_seconds'])

    def test_open_board_receives_live_snapshots_and_local_clock_without_reopening(self):
        root=tk.Tk();root.withdraw();Application._style(SimpleNamespace(root=root))
        reader=PresentationReader(self.store,self.operations,self.app,self.observed)
        app=SimpleNamespace(root=root,controller=self.controller,app=self.app,view_reader=reader,
            closing=False,view_dirty=True,last_view_request=0,activity_center=None,dashboard=None,
            operations_board=None,presentation=None,automation_copy=tk.StringVar(root),
            render=Mock(),last_gc=time.monotonic(),poll_callback=None)
        app.request_presentation=MethodType(Application.request_presentation,app)
        app._poll=MethodType(Application._poll,app)
        board=OperationsBoard(app);app.operations_board=board;identity=board.window
        try:
            self.start('3002');self.emit('2001','RUNNING');app._poll()
            def ui_wait(predicate):
                deadline=time.monotonic()+4
                while not predicate():
                    root.update()
                    if time.monotonic()>deadline:self.fail('Existing Board refresh did not apply stream observation')
                    time.sleep(.01)
            ui_wait(lambda:'Running' in board.tree.set('refresh_weekly_data','status'))
            # The existing one-second Tk clock projects the observed interval.
            previous=board.tree.set('refresh_weekly_data','run_time')
            ui_wait(lambda:board.tree.set('refresh_weekly_data','run_time')!=previous)
            self.emit('2001','OK');self.emit('3002','RUNNING')
            ui_wait(lambda:board.tree.set('refresh_weekly_data','status')=='Completed' and
                    'Running' in board.tree.set(PENDING_ID,'status'))
            self.assertIs(board.window,identity)
            self.assertEqual(len(self.store.rows('SELECT id FROM runs')),1)
            self.emit('3002','OK');self.finish()
            ui_wait(lambda:board.tree.set(PENDING_ID,'status')=='Completed')
        finally:
            app.closing=True
            if app.poll_callback:root.after_cancel(app.poll_callback)
            board.close();reader.close();root.destroy()
