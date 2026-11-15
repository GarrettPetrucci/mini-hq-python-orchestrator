"""Shared manual-week and hover fixtures; no real producer/network/application start."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout,nullcontext
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import importlib.util,io,json,sys,tkinter as tk
from tkinter import ttk
from test_operations_board import BoardFixture
from ui_helpers import wait_for
from mini_hq.gui import Application,COLORS
from mini_hq.operations_ui import OperationsBoard,VisualRunChoice
from mini_hq.department_catalog import PENDING_ID
from mini_hq.operation_runner import manual_visual_plan
from mini_hq import operation_runner as runner

WORK=Path(__file__).resolve().parents[2]
PROJECT=WORK.parents[1]
TARGETS={'3001':'build_consensus_rankings','3002':PENDING_ID,'3003':'render_afc_west_injuries','3004':'render_all_team_injuries'}

class BoardWeekHoverTests(BoardFixture):
    def open_board(self):
        self.app['season']=2026;self.app['week']=9
        root=tk.Tk();root.withdraw();Application._style(SimpleNamespace(root=root))
        executor=ThreadPoolExecutor(max_workers=1)
        app=Mock(root=root,app=self.app,controller=self.controller);app.view_reader.executor=executor
        board=OperationsBoard(app);board.open_details=Mock();root.update_idletasks()
        def close():
            executor.shutdown(wait=True);board.close();root.update_idletasks();root.destroy()
        self.addCleanup(close)
        return root,board
    def request(self,root,board,number,mode,week=9):
        board.manual_week.set(f'2026 Week {week}')
        submit=Mock(wraps=self.controller.submit_visual)
        with patch.object(self.controller,'submit_visual',submit),patch('mini_hq.operations_ui.VisualRunChoice',return_value=SimpleNamespace(result=dict(choice=mode,phase='ON_DEMAND'))),patch('mini_hq.operations_ui.messagebox.askyesno',return_value=True) as confirm:
            board.run_operation(TARGETS[number]);wait_for(root,lambda:submit.called and board.pending_submit is None)
            run=submit.call_args
            row=self.store.rows('SELECT * FROM runs ORDER BY id DESC LIMIT 1')[0]
            self.store.transition(row['id'],'SUCCESS','FIXTURE complete')
            return row,json.loads(row['parameters']),run.args,confirm.call_args.args[1]
    def contrast(self,root,fg,bg):
        def light(color):
            values=[v/65535 for v in root.winfo_rgb(color)]
            linear=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in values]
            return sum(v*w for v,w in zip(linear,(.2126,.7152,.0722)))
        a,b=sorted((light(fg),light(bg)));return (b+.05)/(a+.05)
    def test_one_board_week_selector_and_no_popup_week_selector(self):
        root,board=self.open_board();root.update()
        self.assertEqual(str(board.manual_week_selector.cget('state')),'readonly')
        self.assertEqual(tuple(board.manual_week_selector.cget('values')),tuple(f'2026 Week {w}' for w in range(1,19)))
        self.assertLess(board.manual_week_selector.winfo_rooty(),board.tree.winfo_rooty())
        self.assertNotEqual(board.manual_week_selector.master,board.tree)
        for number in TARGETS:
            dialog=VisualRunChoice.__new__(VisualRunChoice);tk.Toplevel.__init__(dialog,root);dialog.number=number
            try:
                frame=tk.Frame(dialog);dialog.body(frame)
                combos=[w for w in frame.winfo_children() if isinstance(w,ttk.Combobox)]
                self.assertEqual(len(combos),1 if number in ('3002','3003','3004') else 0)
                if combos:self.assertEqual(tuple(combos[0].cget('values')),('WEDNESDAY','SATURDAY','ON_DEMAND'))
                radios=[w for w in frame.winfo_children() if isinstance(w,tk.Radiobutton)]
                for phase in ('WEDNESDAY','SATURDAY','ON_DEMAND') if combos else (None,):
                    if combos:dialog.phase.set(phase)
                    for radio in radios:
                        radio.invoke();dialog.apply();self.assertEqual(dialog.result,dict(choice=radio.cget('value'),phase=None if number=='3002' and radio.cget('value')=='visual' else phase))
            finally:dialog.destroy()
    def test_reporting_week9_routes_all_visual_modes_and_keeps_date_and_schedule_context(self):
        root,board=self.open_board();original=dict(self.app)
        schedules={name:self.store.rows('SELECT * FROM '+name) for name in ('operation_schedules','schedules','background_settings')}
        board.update_context_label();label=board.period_label.cget('text')
        for number in TARGETS:
            for mode in ('full','visual'):
                row,params,args,confirmation=self.request(root,board,number,mode)
                expected=9
                self.assertEqual(args[:2],(TARGETS[number],mode))
                self.assertEqual((params['season'],params['week']),(2026,expected))
                self.assertEqual(params['resolved_period']['execution_week'],8 if number=='3002' else 9)
                self.assertEqual(params['execution_plan'],list(manual_visual_plan(number,mode)[1]))
                self.assertIn('Manual target: 2026 reporting Week 9',confirmation)
                self.assertNotIn('game Week 9',confirmation)
                if number in ('3003','3004'):self.assertEqual(params['phase'],'ON_DEMAND')
        self.assertEqual(self.app,original)
        self.assertEqual(board.request_state()['parameters']['week'],9)
        self.assertEqual(board.period_label.cget('text'),label);self.assertIn('Reporting week of request',label)
        self.assertEqual(schedules,{name:self.store.rows('SELECT * FROM '+name) for name in schedules})
    def test_manual_data_uses_board_week_without_changing_automatic_selection(self):
        from mini_hq import data_policy
        root,board=self.open_board();now=datetime(2026,11,3,15,tzinfo=timezone.utc)
        before=data_policy.occurrences(data_policy.WEEKLY,self.app,now)
        board.manual_week.set('2026 Week 8')
        submit=Mock(wraps=self.controller.submit)
        with patch.object(self.controller,'submit',submit),patch('mini_hq.operations_ui.messagebox.askyesno',return_value=True):
            board.run_operation('refresh_weekly_data');wait_for(root,lambda:submit.called and board.pending_submit is None)
        self.assertEqual(submit.call_args.args[2]['week'],8)
        self.assertEqual(data_policy.occurrences(data_policy.WEEKLY,self.app,now),before)
        self.assertEqual(self.app['week'],9)
    def load_producer(self):
        spec=importlib.util.spec_from_file_location('fixture_week_context',WORK/'fixtures/injury_common.py')
        common=importlib.util.module_from_spec(spec);sys.modules[spec.name]=common;spec.loader.exec_module(common)
        spec=importlib.util.spec_from_file_location('fixture_producer_weeks',WORK/'fixtures/producer_main.py')
        main=importlib.util.module_from_spec(spec);sys.modules[spec.name]=main
        phase=SimpleNamespace(phase_clock=lambda:datetime(2026,11,2,18,tzinfo=timezone.utc),phase_status=Mock(),require_open=Mock(),describe=lambda *a,**k:'Fixture')
        with patch.dict(sys.modules,{'weekly_injury_reports.report_phases':phase}):spec.loader.exec_module(main)
        return main,common
    def test_real_saved_ffp_week_functions_request_actual8_with_reporting9(self):
        root,board=self.open_board();producer,common=self.load_producer()
        refresh=Mock(return_value=dict(complete=True,folder='fixture'))
        modules={'weekly_injury_reports':SimpleNamespace(WeekContext=common.WeekContext),
                 'weekly_performance.workflow':SimpleNamespace(refresh_week=refresh)}
        with patch.dict(sys.modules,modules),patch.object(producer,'check_scripts',return_value=True),patch.object(producer.subprocess,'run',return_value=SimpleNamespace(returncode=0)) as process,redirect_stdout(io.StringIO()):
            for mode in ('full','visual'):
                row,params,args,confirmation=self.request(root,board,'3002',mode)
                refresh.reset_mock();process.reset_mock()
                if mode=='full':self.assertTrue(producer.run_operations(['2001'],params['season'],params['week'],include_visual_followups=False))
                self.assertTrue(producer.run_operations(['3002'],params['season'],params['week']))
                if mode=='full':refresh.assert_called_once_with(2026,8,project=producer.PROJECT_FOLDER)
                else:refresh.assert_not_called()
                process.assert_called_once();command=process.call_args.args[0]
                self.assertEqual(command[command.index('--week')+1],'8')
                self.assertEqual(command[command.index('--depth-report-week')+1],'9')
                self.assertEqual(command[command.index('--injury-report-week')+1],'9')
    def test_saved_ffp_rankings_and_injury_plans_keep_reporting_week9(self):
        root,board=self.open_board();producer,common=self.load_producer()
        producer_phase=SimpleNamespace(require_open=Mock())
        def factory(season,week,**kwargs):
            return SimpleNamespace(action=lambda option:(calls.append(({'3':'2004','4':'2005','5':'3003','6':'3004'}[option],season,week)) or True))
        session=Mock(side_effect=factory)
        keys={op.legacy_id or op.id:op.id for op in producer.OPERATION_REGISTRY.values()}
        for number in ('3001','3003','3004'):
            for mode in ('full','visual'):
                row,params,args,confirmation=self.request(root,board,number,mode)
                calls=[];session.reset_mock()
                registry={key:replace(value,runner=lambda s,w,key=key:(calls.append((keys[key],s,w)) or True)) for key,value in producer.PROCESS_REGISTRY.items()}
                modules={'main':producer,'player_profiles.execution':SimpleNamespace(producer_lock=lambda project:nullcontext()),
                         'weekly_injury_reports.report_phases':producer_phase,'weekly_injury_reports.on_demand':SimpleNamespace(OnDemandSession=session)}
                with patch.dict(sys.modules,modules),patch.object(producer,'PROCESS_REGISTRY',registry),patch.object(runner,'writer_state'),patch.object(runner,'publication_state'),redirect_stdout(io.StringIO()):
                    self.assertTrue(runner.dispatch(self.directory,number,params['season'],params['week'],phase=params.get('phase'),visual_mode=mode))
                self.assertEqual(calls,[(n,2026,9) for n in manual_visual_plan(number,mode)[1]])
                if number in ('3003','3004'):self.assertEqual(session.call_args.args,(2026,9))
                else:session.assert_not_called()

    def test_reporting_week18_chart_uses_supported_reporting_week18(self):
        root,board=self.open_board();board.manual_week.set('2026 Week 18')
        before=len(self.store.rows('SELECT id FROM runs'))
        with patch('mini_hq.operations_ui.VisualRunChoice',return_value=SimpleNamespace(result=dict(choice='visual',phase=None))),patch('mini_hq.operations_ui.messagebox.askyesno',return_value=True) as confirm,patch('mini_hq.operations_ui.messagebox.showerror') as error:
            board.run_operation(PENDING_ID);wait_for(root,lambda:board.pending_submit is None)
        self.assertIn('reporting Week 18',confirm.call_args.args[1])
        self.assertNotIn('Week 19',confirm.call_args.args[1]);error.assert_not_called()
        self.assertEqual(len(self.store.rows('SELECT id FROM runs')),before+1)
    def test_original_hover_mismatch_and_fixed_shared_state_contrast(self):
        root,board=self.open_board();style=ttk.Style(root)
        spec=importlib.util.spec_from_file_location('mini_hq._installed_hover_gui',PROJECT/'mini_hq/gui.py')
        old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
        original_root=tk.Tk();original_root.withdraw();old.Application._style(SimpleNamespace(root=original_root))
        observed={}
        try:
            original_style=ttk.Style(original_root)
            for name in ('TCheckbutton','TRadiobutton','TCombobox','Treeview.Heading'):
                bg=original_style.lookup(name,'background',('active',));fg=original_style.lookup(name,'foreground',('active',))
                observed[name]=dict(background=bg,foreground=fg,contrast=self.contrast(original_root,fg,bg))
                self.assertLess(observed[name]['contrast'],4.5)
        finally:original_root.destroy()
        corrected={}
        for name in ('TButton','TCheckbutton','TRadiobutton','TCombobox','Treeview.Heading','TNotebook.Tab'):
            normal=style.lookup(name,'background')
            corrected[name]={}
            for states in (('active',),('pressed',),('active','selected'),('active','pressed')):
                bg=style.lookup(name,'background',states);fg=style.lookup(name,'foreground',states)
                self.assertGreaterEqual(self.contrast(root,fg,bg),4.5)
                corrected[name][str(states)]=dict(background=bg,foreground=fg)
            self.assertEqual(style.lookup(name,'background'),normal)
        (WORK/'hover_state_evidence.json').write_text(json.dumps(dict(original=observed,corrected=corrected),indent=2),encoding='utf-8')
    def test_actual_inactive_checkbox_hover_leave_and_existing_controls(self):
        root,board=self.open_board();root.update()
        def children(widget):
            for child in widget.winfo_children():
                yield child;yield from children(child)
        inactive=next(w for w in children(board.window) if isinstance(w,ttk.Checkbutton) and w.cget('text')=='Show inactive')
        style=ttk.Style(root);normal=style.lookup('TCheckbutton','background',inactive.state())
        inactive.event_generate('<Enter>');root.update()
        self.assertIn('active',inactive.state())
        bg=style.lookup('TCheckbutton','background',inactive.state());fg=style.lookup('TCheckbutton','foreground',inactive.state())
        self.assertGreaterEqual(self.contrast(root,fg,bg),4.5)
        inactive.invoke();self.assertTrue(board.show_inactive.get())
        inactive.event_generate('<Leave>');root.update()
        self.assertNotIn('active',inactive.state())
        self.assertEqual(style.lookup('TCheckbutton','background',inactive.state()),normal)
        board.department_filter.set('Data Operations');root.update_idletasks()
        self.assertEqual(board.department.get(),'Data Operations')
        command=board.tree.heading('number')['command'];root.tk.call(command)
        self.assertTrue(board.reverse)
