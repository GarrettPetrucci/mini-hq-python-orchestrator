"""Disposable Board projection fixtures; never launch a producer or scheduler."""
import hashlib
import json
from pathlib import Path
from unittest.mock import patch, Mock
import tkinter as tk
from test_operations_board import BoardFixture
from mini_hq.board_visuals import VISUALS, recorded_steps
from mini_hq.department_catalog import PENDING_ID, board_operations, reject_pending
from mini_hq.monitoring import operations_board_snapshot
from mini_hq.board_runtime import runtime_cells
from mini_hq.operations_ui import OperationsBoard, OperationDetails

PROJECT=Path(__file__).resolve().parents[4]

class VisualBoardTests(BoardFixture):
    def step(self,option,text,state='SUCCESS',events=False,**fields):
        path=self.directory/'state/logs'/('step_'+str(len(list((self.directory/'state/logs').glob('*'))))+'.stdout.log')
        path.write_text(text,encoding='utf-8')
        execution=dict(command=['fixture'],stdout_path=str(path),stderr_path='',elapsed_seconds=120)
        result=dict(launcher='subprocess',execution=execution,exit_code=0,execution_state='completed')
        run=self.seed(option=option,state=state,result=json.dumps({} if events else result),**fields)
        if events:
            self.store.execute('INSERT INTO events(run_id,timestamp,state,message,data,level) VALUES(?,?,?,?,?,?)',(run,self.store.run(run)['started_at'],'RUNNING','Producer child started',json.dumps(execution),'INFO'))
        return run

    def row(self,identifier,payload=None):
        return next(r for r in (payload or self.payload())['rows'] if r['operation_id']==identifier)

    def test_saved_run25_actual_log(self):
        source=PROJECT/'runtime/logs/run_000025_280bba9177d84366810557f0a57912c1.stdout.log'
        journal=PROJECT/'runtime/logs/run_000025.jsonl'
        lines=[json.loads(line) for line in journal.read_text().splitlines() if line]
        before=hashlib.sha256(source.read_bytes()).hexdigest()
        self.step(11,source.read_text(encoding='utf-8'),id=25,started_at=lines[0]['timestamp'],ended_at=lines[-1]['timestamp'])
        payload=self.payload(operation_id='build_consensus_rankings')
        row=self.row('build_consensus_rankings',payload)
        self.assertEqual(row['table']['status'],'Completed')
        self.assertIn('Nov 1, 3:55 PM',row['table']['last_ran'])
        self.assertNotIn('Parent',row['table']['last_ran'])
        self.assertIn('Week 8',row['table']['last_ran'])
        self.assertEqual(runtime_cells(row['table']),('\u2014','\u2014'))
        self.assertEqual(payload['selected']['history']['runs'][0]['run_id'],25)
        self.assertIn('[3001]',payload['selected']['run_detail']['diagnostics']['stdout'])
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),before)

    def test_weekly_success_and_parent_only_is_not_success(self):
        self.step(1,'[3002] Charts [RUNNING]\n[3002] Charts [OK]\n')
        self.assertEqual(self.row(PENDING_ID)['table']['status'],'Completed')
        self.step(11,'[2003] Rankings [OK]\n')
        self.assertEqual(self.row('build_consensus_rankings')['table']['status'],'Unknown')

    def test_injury_visuals_are_independent_despite_parent_failure(self):
        self.step(4,'[3003] AFC [RUNNING]\n[3003] AFC [FAILED]\n[3004] All [RUNNING]\n[3004] All [OK]\n',state='FAILED')
        self.assertEqual(self.row('render_afc_west_injuries')['table']['status'],'Failed')
        self.assertEqual(self.row('render_all_team_injuries')['table']['status'],'Completed')

    def test_both_injury_successes(self):
        self.step(4,'[3003] AFC [OK]\n[3004] All [OK]\n')
        for identifier in ('render_afc_west_injuries','render_all_team_injuries'):
            self.assertEqual(self.row(identifier)['table']['status'],'Completed')

    def test_running_uses_child_event_and_expires_with_parent(self):
        run=self.step(1,'[3002] Charts [RUNNING]\n',state='RUNNING',events=True)
        self.assertEqual(self.row(PENDING_ID)['table']['status'],'Running')
        self.assertEqual(self.row(PENDING_ID,self.payload(observed=False))['table']['status'],'Running (unconfirmed)')
        self.store.execute("UPDATE runs SET state='SUCCESS',ended_at=? WHERE id=?",('2026-10-23T18:00:00+00:00',run))
        self.assertEqual(self.row(PENDING_ID)['table']['status'],'Unknown')

    def test_explicit_failure_without_start_and_parent_success(self):
        self.step(1,'[3002] Charts [FAILED]\n')
        self.assertEqual(self.row(PENDING_ID)['table']['status'],'Failed')

    def test_no_marker_no_runtime_and_old_incomplete_is_unknown(self):
        self.step(11,'[3001] Rankings [RUNNING]\n')
        self.assertEqual(self.row('build_consensus_rankings')['table']['status'],'Unknown')
        self.assertEqual(runtime_cells(self.row('build_consensus_rankings')['table']),('\u2014','\u2014'))

    def test_previous_history_durations_are_not_parent_durations(self):
        for _ in range(2):self.step(1,'[3002] Charts [RUNNING]\n[3002] Charts [OK]\n')
        payload=self.payload(operation_id=PENDING_ID)
        self.assertEqual(runtime_cells(self.row(PENDING_ID,payload)['table']),('\u2014','\u2014'))
        self.assertEqual(len(payload['selected']['history']['runs']),2)
        self.assertTrue(all(r['elapsed_seconds'] is None for r in payload['selected']['history']['runs']))
        self.assertIsNone(payload['selected']['run_detail']['diagnostics']['exit_code'])
        foreign=self.payload(operation_id=PENDING_ID,run_id=99999)
        self.assertIsNone(foreign['selected']['run_detail'])

    def test_next_expected_uses_upstream_projection(self):
        payload=self.payload()
        for identifier,(_,parent,number) in VISUALS.items():
            table=self.row(identifier,payload)['table']
            upstream=self.row('refresh_injury_data' if number=='2005' else parent,payload)['table']
            self.assertIn('(Automatic)',table['next_run'])
            self.assertNotIn('Expected after',table['next_run'])
            if not table['next_run'].startswith('Disabled'):
                self.assertEqual(table['next_sort'],upstream['next_sort'])
                if not table['next_sort']:self.assertIn(upstream['next_run'],table['next_run'])

    def test_data_rows_history_and_schedules_unchanged(self):
        self.step(1,'[3002] Charts [OK]\n')
        before={table:self.store.rows('SELECT * FROM '+table) for table in ('runs','events','operation_schedules','background_settings')}
        with patch('mini_hq.board_visuals.project_visuals'):
            original=self.payload()
        candidate=self.payload()
        for row in original['rows']:
            if row['operation_id'] not in VISUALS:self.assertEqual(row,self.row(row['operation_id'],candidate))
        self.assertEqual(before,{table:self.store.rows('SELECT * FROM '+table) for table in before})
        with self.assertRaises(PermissionError):reject_pending(PENDING_ID)

    def test_demo_and_plan_lines_do_not_count(self):
        self.step(1,'[3002] Charts [OK]\n',mode='demo')
        self.step(11,'[3001] Build & Open Consensus Rankings\nSTEP 2/2 | [3001] Rankings\n')
        self.assertEqual(self.row(PENDING_ID)['table']['status'],'Unknown')
        self.assertEqual(self.row('build_consensus_rankings')['table']['status'],'Unknown')

    def test_log_path_boundary(self):
        path=self.directory/'outside.log';path.write_text('[3001] Rankings [OK]')
        self.assertEqual(recorded_steps(str(path),self.directory/'state/logs'),{})

    def test_3002_existing_board_details_show_parent_evidence(self):
        self.step(1,'[3002] Charts [RUNNING]\n[3002] Charts [OK]\n')
        root=tk.Tk();root.withdraw()
        app=Mock(root=root,app=self.app,controller=self.controller)
        board=OperationsBoard(app)
        try:
            board.choose(PENDING_ID);board.tree.selection_set(PENDING_ID)
            detail=board.open_details();self.assertIsInstance(detail,OperationDetails)
            payload=self.payload(operation_id=PENDING_ID)
            board.apply_snapshot(payload);root.update_idletasks()
            self.assertEqual(board.tree.set(PENDING_ID,'status'),'Completed')
            self.assertEqual(detail.status_label.cget('text'),'Completed')
            self.assertIn('3002',detail.operation_title.cget('text'))
            self.assertIn('Completed',detail.history_tree.item(detail.history_tree.get_children()[0])['values'][-1])
            self.assertEqual(board.request_state()['operation_id'],PENDING_ID)
            self.assertFalse(board.registry[PENDING_ID].get('production_enabled',False))
        finally:
            board.close();root.update_idletasks();root.destroy()
