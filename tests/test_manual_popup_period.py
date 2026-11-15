"""Real modal UI -> controller -> adapter -> copied FFP; all producers/processes are doubles."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack,nullcontext,redirect_stdout
from dataclasses import replace
from datetime import datetime,timezone
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock,patch

from test_operations_board import BoardFixture
from ui_helpers import wait_for
from mini_hq.config import ROOT
from mini_hq.gui import Application
from mini_hq.operations_ui import OperationsBoard,VisualRunChoice
from mini_hq.subprocess_adapter import OperationAdapter
from mini_hq.department_catalog import PENDING_ID
from mini_hq import operation_runner as runner,data_policy

WORK=ROOT.parent
TARGETS={'3001':'build_consensus_rankings','3002':PENDING_ID,
         '3003':'render_afc_west_injuries','3004':'render_all_team_injuries'}
PLANS={'3001':['2001','2003','3001'],'3002':['2001','2003','2004','3002'],
       '3003':['2001','2003','2004','2005','3003'],
       '3004':['2003','2004','2005','3004']}

class PopupPeriodPathTests(BoardFixture):
    def setUp(self):
        super().setUp()
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.app.update(season=2026,week=9)
        self.commands=[];self.entries=[];self.executed=[];self.observations=[];self.tk_errors=[]
        self.refresh=Mock(return_value=dict(complete=True,folder='fixture'))
        self.chart=Mock(return_value=SimpleNamespace(returncode=0))
        phase=SimpleNamespace(phase_clock=lambda:datetime(2026,11,3,20,tzinfo=timezone.utc),
            phase_status=Mock(),require_open=Mock(return_value=('SATURDAY',None)),describe=lambda *a,**k:'Fixture')
        self.stack.enter_context(patch.dict(sys.modules,{'weekly_injury_reports.report_phases':phase}))
        def load(name,path):
            spec=importlib.util.spec_from_file_location(name,path)
            module=importlib.util.module_from_spec(spec)
            self.stack.enter_context(patch.dict(sys.modules,{name:module}))
            spec.loader.exec_module(module);return module
        common=load('_popup_common',WORK/'fixtures/injury_common.py')
        self.producer=load('_popup_producer',WORK/'fixtures/producer_main.py')
        self.producer.PROJECT_FOLDER=Path(self.app['source_project'])
        self.producer.check_scripts=lambda paths:True
        self.producer.subprocess=SimpleNamespace(run=self.chart,CalledProcessError=subprocess.CalledProcessError)
        keys={op.legacy_id or op.id:op.id for op in self.producer.OPERATION_REGISTRY.values()}
        def callback(number,season,week):
            self.executed.append((number,season,week))
            if number=='2001':return self.producer.refresh_fantasy_data(season,week)
            if number=='3002':return self.producer.build_weekly_fantasy_charts(season,week)
            return True
        self.producer.PROCESS_REGISTRY={key:replace(value,runner=lambda s,w,n=keys[key]:callback(n,s,w))
                                       for key,value in self.producer.PROCESS_REGISTRY.items()}
        original=self.producer.run_operations
        def entry(choices,season,week,**options):
            self.entries.append(dict(choices=list(choices),season=season,week=week,
                phase=options.get('report_phase'),followups=options.get('include_visual_followups','default')))
            return original(choices,season,week,**options)
        self.producer.run_operations=entry
        def session(season,week,**kwargs):
            return SimpleNamespace(action=lambda key:callback(keys[key],season,week))
        self.stack.enter_context(patch.dict(sys.modules,{
            'main':self.producer,'weekly_injury_reports':SimpleNamespace(WeekContext=common.WeekContext),
            'weekly_performance.workflow':SimpleNamespace(refresh_week=self.refresh),
            'player_profiles.execution':SimpleNamespace(producer_lock=lambda project:nullcontext()),
            'weekly_injury_reports.on_demand':SimpleNamespace(OnDemandSession=session)}))
        for name in ('writer_state','publication_state'):self.stack.enter_context(patch.object(runner,name))
        # Cold inputs keep the matrix on the execution path; reuse has its own regression suite.
        self.stack.enter_context(patch.object(runner,'producer_references',return_value=None))
        interpreter=self.directory/'fixture.exe';interpreter.write_bytes(b'fixture')
        self.app['source_interpreter']=str(interpreter)
        self.controller.launcher=OperationAdapter(self.app,self.directory/'state')
        self.controller.launcher.busy=Mock(return_value=False)
        self.stack.enter_context(patch('mini_hq.subprocess_adapter.subprocess.Popen',side_effect=self.child))
        self.root=tk.Tk();self.root.withdraw();Application._style(SimpleNamespace(root=self.root))
        self.root.report_callback_exception=lambda *args:self.tk_errors.append(str(args[1]))
        self.reader=ThreadPoolExecutor(max_workers=1)
        app=Mock(root=self.root,app=self.app,controller=self.controller)
        app.view_reader.executor=self.reader
        self.board=OperationsBoard(app);self.board.open_details=Mock()
        self.root.update()

    def tearDown(self):
        self.reader.shutdown(wait=True)
        self.board.close();self.root.update_idletasks();self.root.destroy()
        super().tearDown()

    def child(self,command,**kwargs):
        """The actual adapter command reaches real dispatch with a copied FFP boundary."""
        self.commands.append(command[:])
        def argument(flag,default=None):return command[command.index(flag)+1] if flag in command else default
        stream=io.StringIO();output=runner.StepOutput(stream);evidence={}
        with redirect_stdout(output):
            success=runner.dispatch(Path(argument('--project')),argument('--operation'),
                int(argument('--season')),int(argument('--week')),argument('--phase'),
                '--use-ollama' in command,visual_mode=argument('--visual-mode'),
                history=json.loads(argument('--reuse-history','[]')),output=output,evidence=evidence)
        raw=(stream.getvalue()+runner.EVIDENCE_PREFIX+json.dumps(dict(evidence,steps=output.steps))+'\n').encode()
        return SimpleNamespace(pid=123,stdout=io.BytesIO(raw),stderr=io.BytesIO(),wait=lambda:0 if success else 1)

    def request(self,number,mode,week,change_during_dialog=None,cancel=False):
        self.commands.clear();self.entries.clear();self.executed.clear()
        self.refresh.reset_mock();self.chart.reset_mock()
        self.board.manual_week_selector.set(f'2026 Week {week}')
        self.board.manual_week_selector.event_generate('<<ComboboxSelected>>')
        identifier=TARGETS[number];popup=[];callback_errors=[];confirmations=[]
        def widgets(parent):
            for widget in parent.winfo_children():
                yield widget;yield from widgets(widget)
        def answer(attempt=0):
            dialogs=[w for w in widgets(self.root) if isinstance(w,VisualRunChoice)]
            if not dialogs or dialogs[0].grab_current()!=dialogs[0]:
                if attempt<150:self.root.after(20,lambda:answer(attempt+1));return
                callback_errors.append('Real modal popup did not become ready')
                for dialog in dialogs:dialog.cancel()
                return
            dialog=dialogs[0]
            try:
                popup.append(dialog.title())
                self.assertIn(f'2026 reporting Week {week}',dialog.title())
                self.assertEqual(dialog.number,number)
                if change_during_dialog is not None:
                    self.board.manual_week_selector.set(f'2026 Week {change_during_dialog}')
                if cancel:dialog.cancel();return
                dialog.choice.set(mode)
                if dialog.phase is not None:dialog.phase.set('ON_DEMAND')
                dialog.ok()  # Real validate/apply/cancel and modal return.
            except BaseException as error:
                callback_errors.append(repr(error));dialog.cancel()
        def confirm(title,text,**kwargs):
            confirmations.append(text)
            self.assertIn(f'Manual target: 2026 reporting Week {week}',text)
            return True
        before=self.store.rows('SELECT id FROM runs')
        self.board.tree.see(identifier);self.root.update();self.board.place_run_buttons()
        self.assertIn(identifier,self.board.run_buttons)
        self.root.after(20,answer)
        with patch('mini_hq.operations_ui.messagebox.askyesno',side_effect=confirm), \
             patch('mini_hq.operations_ui.messagebox.showerror') as error:
            self.board.run_buttons[identifier].invoke()  # Actual Board Run button and popup.
            self.assertEqual(callback_errors,[])
            if cancel:
                self.assertEqual(self.store.rows('SELECT id FROM runs'),before)
                self.assertEqual(confirmations,[]);self.assertEqual(self.commands,[])
                self.assertIsNone(self.board.pending_submit);return
            wait_for(self.root,lambda:self.board.pending_submit is None and len(self.store.rows('SELECT id FROM runs'))>len(before))
            error.assert_not_called()
        row=self.store.rows('SELECT * FROM runs ORDER BY id DESC LIMIT 1')[0]
        parameters=json.loads(row['parameters'])
        self.assertEqual((parameters['season'],parameters['week']),(2026,week))
        self.controller._advance_operation(row,parameters)
        self.controller.production_jobs[row['id']].result(timeout=5)
        self.controller._advance_operation(self.store.run(row['id']),parameters)
        self.assertEqual(self.store.run(row['id'])['state'],'SUCCESS')
        self.assertEqual(len(self.commands),1)
        command=self.commands[0]
        self.assertEqual(command[command.index('--week')+1],str(week))
        self.assertEqual(command[command.index('--visual-mode')+1],mode)
        self.assertEqual(self.executed,[(n,2026,week) for n in (PLANS[number] if mode=='full' else [number])])
        self.assertTrue(all(entry['week']==week for entry in self.entries))
        if mode=='full' and '2001' in PLANS[number]:self.refresh.assert_called_once_with(2026,week-1,project=Path(self.app['source_project']))
        else:self.refresh.assert_not_called()
        if number=='3002':
            self.chart.assert_called_once()
            args=self.chart.call_args.args[0]
            self.assertEqual(args[args.index('--week')+1],str(week-1))
            self.assertEqual(args[args.index('--depth-report-week')+1],str(week))
            self.assertEqual(args[args.index('--injury-report-week')+1],str(week))
        else:self.chart.assert_not_called()
        self.assertEqual(self.tk_errors,[])
        self.observations.append(dict(number=number,mode=mode,reporting_week=week,popup_title=popup[0],
            confirmation=confirmations[0],stored_parameters=parameters,adapter_command=command,
            ffp_entries=self.entries[:],actual_operation_contexts=self.executed[:],
            completed_refresh_week=self.refresh.call_args.args[1] if self.refresh.called else None,
            chart_command=self.chart.call_args.args[0] if self.chart.called else None))

    def test_native_popup_to_ffp_all_four_modes_week9_to7_to8(self):
        settings={name:self.store.rows('SELECT * FROM '+name) for name in ('operation_schedules','schedules','background_settings')}
        now=datetime(2026,11,3,21,tzinfo=timezone.utc)
        automatic=data_policy.occurrences(data_policy.WEEKLY,self.app,now)
        for week in (9,7,8):
            for number in TARGETS:
                for mode in ('full','visual'):
                    with self.subTest(week=week,number=number,mode=mode):self.request(number,mode,week)
        self.assertEqual(self.app['week'],9)
        self.assertEqual(data_policy.occurrences(data_policy.WEEKLY,self.app,now),automatic)
        self.assertEqual({name:self.store.rows('SELECT * FROM '+name) for name in settings},settings)
        (WORK/'ui_to_execution_captures.json').write_text(json.dumps(self.observations,indent=2),encoding='utf-8')

    def test_open_dialog_period_is_the_confirmed_and_executed_period(self):
        self.request('3002','full',7,change_during_dialog=8)
        self.assertEqual(self.board.manual_week.get(),'2026 Week 8')
        self.request('3002','visual',8)

    def test_native_popup_cancel_does_not_submit_or_execute(self):
        self.request('3003','full',7,cancel=True)
