"""Manual launch fixtures; no live producer, scheduler thread or shell launch."""
from contextlib import ExitStack,nullcontext,redirect_stdout
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime,timezone
import importlib.util,io,json,os,sys,types,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import tkinter as tk
from test_operations_board import BoardFixture
from test_activity import NOW
from ui_helpers import wait_for
from mini_hq import operation_runner as runner
from mini_hq.subprocess_adapter import OperationAdapter
from mini_hq.department_catalog import PENDING_ID,catalog,display_number
from mini_hq.operations_ui import OperationsBoard,VisualRunChoice,default_manual_injury_phase

TARGETS={'3001':'build_consensus_rankings','3002':PENDING_ID,'3003':'render_afc_west_injuries','3004':'render_all_team_injuries'}

def saved_producer_main():
    from mini_hq.config import ROOT
    work=ROOT.parent if ROOT.name=='stage' else ROOT/'runtime/full_pipeline_reuse_2026_11_02'
    return work/'fixtures/producer_main.py'

def marker_producer(producer):
    """Existing main markers are required to observe which steps actually ran."""
    producer.AUTOMATIC_REPORTS={'2001':('3002',),'2003':('3001',),'2005':('3003','3004')}
    def execute(choices,season,week,**options):
        selected=list(choices)
        for data,visuals in producer.AUTOMATIC_REPORTS.items():
            if options.get('include_visual_followups',True) and data in choices and not (data=='2005' and options.get('injury_session') is not None):
                selected.extend(visuals)
        priority=['2001','3002','2002','2003','3001','2004','2005','3003','3004']
        for number in sorted(set(selected),key=priority.index):
            print(f'[{number}] Fixture [RUNNING]');print(f'[{number}] Fixture [OK]')
        return producer.run_operations.return_value
    producer.run_operations.side_effect=execute

def expected_manual_calls(number,choice,phase,session=None):
    if choice=='visual':
        options={'injury_session':session} if session is not None else {}
        return [unittest.mock.call([number],2026,8,report_phase=phase,use_ollama=False,include_visual_followups=False,**options)]
    calls=[]
    for upstream in runner.manual_visual_plan(number,'full')[0]:
        week=8
        choices=[upstream];options={}
        if upstream in ('2004','2005') and session is not None:
            options['injury_session']=session
        calls.append(unittest.mock.call(choices,2026,week,report_phase=phase,use_ollama=False,include_visual_followups=False,**options))
    options={'injury_session':session} if session is not None else {}
    calls.append(unittest.mock.call([number],2026,8,report_phase=phase,use_ollama=False,include_visual_followups=False,**options))
    return calls

class ManualAdmissionTests(BoardFixture):
    def params(self,**fields):return dict(season=2026,week=8,production_confirmed=True,**fields)
    def test_choices_create_one_existing_run_per_manual_request_and_no_schedule_change(self):
        schedules={name:self.store.rows('SELECT * FROM '+name) for name in ('operation_schedules','schedules','background_settings')}
        for number,identifier in TARGETS.items():
            for choice in ('full','visual'):
                params=self.params(**({'phase':'SATURDAY'} if number in ('3003','3004') or (number=='3002' and choice=='full') else {}))
                before=len(self.store.rows('SELECT id FROM runs'))
                run_id=self.controller.submit_visual(identifier,choice,params);run=self.store.run(run_id);actual=json.loads(run['parameters'])
                self.assertEqual(len(self.store.rows('SELECT id FROM runs')),before+1)
                self.assertEqual(run['operation_id'],identifier);self.assertEqual(run['trigger'],'manual')
                self.assertEqual(actual['visual_number'],number);self.assertEqual(actual['execution_plan'],list(runner.manual_visual_plan(number,choice)[1]))
                self.assertEqual(self.controller.submit_visual(identifier,choice,params),run_id)
                self.store.transition(run_id,'SUCCESS','FIXTURE complete',result={'launcher':'subprocess','execution_state':'completed','exit_code':0})
        for name,rows in schedules.items():self.assertEqual(self.store.rows('SELECT * FROM '+name),rows)
        self.assertTrue(next(e for e in catalog() if e.number=='3002').pending)
        self.assertNotIn(PENDING_ID,self.controller.operations)
    def test_confirmation_modes_phase_and_draining_are_guarded(self):
        for choice in ('bad','ON_DEMAND'):
            with self.assertRaises(ValueError):self.controller.submit_visual(PENDING_ID,choice,self.params())
        with self.assertRaises(PermissionError):self.controller.submit_visual(PENDING_ID,'visual',dict(season=2026,week=8))
        for phase in (None,'UNSUPPORTED_PHASE'):
            with self.assertRaises(ValueError):self.controller.submit_visual(TARGETS['3004'],'full',self.params(phase=phase))
        self.controller.draining=True
        with self.assertRaises(PermissionError):self.controller.submit_visual(PENDING_ID,'full',self.params(phase='ON_DEMAND'))
        self.assertEqual(self.store.rows('SELECT id FROM runs'),[])
    def test_overlapping_existing_and_visual_requests_do_not_duplicate(self):
        run=self.controller.submit_visual(TARGETS['3003'],'full',self.params(phase='SATURDAY'))
        with self.assertRaises(ValueError):self.controller.submit_visual(TARGETS['3004'],'full',self.params(phase='SATURDAY'))
        with self.assertRaises(ValueError):self.controller.submit('refresh_rankings_sources','real',self.params())
        self.store.transition(run,'FAILED','FIXTURE finish')
        self.controller.submit('refresh_weekly_data','real',self.params())
        self.controller.submit_visual(PENDING_ID,'visual',self.params())  # 2001 no longer executes 3002.
    def test_automatic_admission_stays_off_for_visuals_and_pending_generic_stays_rejected(self):
        for identifier in TARGETS.values():
            with self.assertRaises((PermissionError,ValueError)):self.controller._submit_operation(identifier,self.params(),None,'scheduled')
        with self.assertRaises(PermissionError):self.controller.submit(PENDING_ID,'real',self.params())
        self.assertTrue(all(not op['production_enabled'] for op in self.operations if op['id'] in TARGETS.values()))
    def test_existing_dispatch_lane_calls_one_launcher_and_reuses_busy_and_failure_handling(self):
        self.controller.launcher.busy=Mock(return_value=True)
        run_id=self.controller.submit_visual(PENDING_ID,'visual',self.params())
        run=self.store.run(run_id);params=json.loads(run['parameters'])
        self.controller._advance_operation(run,params);self.assertEqual(self.store.run(run_id)['state'],'QUEUED')
        self.controller.launcher.busy.return_value=False
        def execute(number,parameters,run_id,progress):
            self.assertEqual((number,parameters['visual_mode']),('3002','visual'))
            progress('Fixture child start',dict(started_at=NOW.isoformat()))
            return dict(launcher='subprocess',exit_code=1,execution_state='failed',error='FIXTURE failure')
        self.controller.launcher.execute=Mock(side_effect=execute)
        self.controller._advance_operation(run,params)
        self.controller.production_jobs[run_id].result()
        self.controller._advance_operation(self.store.run(run_id),params)
        self.assertEqual(self.store.run(run_id)['state'],'FAILED');self.controller.launcher.execute.assert_called_once()
    def test_visual_and_sibling_markers_in_manual_history_preserve_own_status(self):
        from mini_hq.monitoring import run_presentation
        for number in ('3002','3003'):
            run_id=self.controller.submit_visual(TARGETS[number],'full',self.params(**({'phase':'SATURDAY'} if number in ('3002','3003') else {})))
            path=self.directory/'state/logs'/('visual_'+number+'.stdout.log')
            text='[3002] Charts [OK]\n' if number=='3002' else '[3001] Rankings [OK]\n[3003] AFC [FAILED]\n[3004] All [OK]\n'
            path.write_text(text,encoding='utf-8')
            self.store.execute("UPDATE runs SET state='FAILED',started_at=?,ended_at=?,result=? WHERE id=?",(NOW.isoformat(),NOW.isoformat(),json.dumps(dict(launcher='subprocess',execution=dict(command=['fixture'],stdout_path=str(path)))),run_id))
            if number=='3002':self.assertEqual(run_presentation(self.store.run(run_id),self.operations,self.app,NOW)['display_number'],'3002')
        payload=self.payload(parameters=dict(season=2026,week=8))
        status={r['operation_id']:r['table']['status'] for r in payload['rows']}
        self.assertEqual(status[PENDING_ID],'Failed');self.assertEqual(status[TARGETS['3001']],'Completed')
        self.assertEqual(status[TARGETS['3003']],'Failed');self.assertEqual(status[TARGETS['3004']],'Completed')

    def test_full_pipeline_honors_existing_upstream_enabled_flags(self):
        self.controller.operations['refresh_rankings_sources']['production_enabled']=False
        with self.assertRaises(PermissionError):self.controller.submit_visual(TARGETS['3001'],'full',self.params())
        self.assertEqual(self.store.rows('SELECT id FROM runs'),[])
        self.controller.submit_visual(TARGETS['3001'],'visual',self.params())

    def test_pending_manual_request_does_not_erase_last_recorded_visual_result(self):
        from test_visual_board_visibility import VisualBoardTests
        VisualBoardTests.step(self,11,'[3001] Rankings [RUNNING]\n[3001] Rankings [OK]\n')
        before=next(r for r in self.payload()['rows'] if r['operation_id']==TARGETS['3001'])['table']
        run_id=self.controller.submit_visual(TARGETS['3001'],'full',self.params())
        selected=self.payload(operation_id=TARGETS['3001'],parameters=dict(season=2026,week=8))['selected'];after=selected['row']['table']
        self.assertEqual(after['status'],'Queued');self.assertEqual(after['last_sort'],'')  # The other-week result cannot appear here.
        self.assertEqual(selected['history']['runs'][0]['run_id'],run_id)
        self.assertEqual(selected['run_detail']['view']['request_state'],'QUEUED')

    def test_early_failure_keeps_selected_manual_history_and_logs(self):
        run_id=self.controller.submit_visual(PENDING_ID,'visual',self.params())
        self.store.transition(run_id,'FAILED','FIXTURE producer precheck failed',result={'launcher':'subprocess','execution_state':'failed','error':'FIXTURE early failure'})
        selected=self.payload(operation_id=PENDING_ID,parameters=dict(season=2026,week=8))['selected']
        self.assertEqual(selected['history']['runs'][0]['run_id'],run_id)
        self.assertEqual(selected['row']['table']['status'],'Failed')
        self.assertEqual(selected['run_detail']['technical_context']['parent_run']['state'],'FAILED')

    def test_existing_automatic_occurrence_remains_unconsumed_until_overlapping_manual_run_ends(self):
        from mini_hq import data_policy as policy
        now=datetime(2026,10,27,15,tzinfo=timezone.utc)
        self.store.set_setting('option1_automation_enabled',True)
        occurrence=policy.occurrences(policy.WEEKLY,self.app,now)[-1]
        run_id=self.controller.submit_visual(PENDING_ID,'full',self.params(phase='ON_DEMAND'))
        slots=self.store.rows('SELECT * FROM schedule_slots')
        self.assertIsNone(self.controller._submit_operation(policy.WEEKLY,occurrence,None,'catch_up',now))
        self.assertEqual(self.store.rows('SELECT * FROM schedule_slots'),slots)
        self.store.transition(run_id,'FAILED','FIXTURE finished')
        scheduled=self.controller._submit_operation(policy.WEEKLY,occurrence,None,'catch_up',now)
        run=self.store.run(scheduled);params=json.loads(run['parameters'])
        self.assertEqual(run['operation_id'],policy.WEEKLY);self.assertNotIn('visual_mode',params)
        self.assertEqual(run['trigger'],'catch_up')


class ChildRoutingTests(unittest.TestCase):
    def test_manual_dispatch_selects_existing_main_operations_without_explicit_automatic_duplicates(self):
        producer=Mock();profiles=SimpleNamespace(producer_lock=Mock(side_effect=lambda project:nullcontext()))
        marker_producer(producer)
        phases=SimpleNamespace(require_open=Mock())
        with patch.dict(sys.modules,{'main':producer,'player_profiles.execution':profiles,'weekly_injury_reports.report_phases':phases}),patch.object(runner,'writer_state'),patch.object(runner,'publication_state'):
            for number in TARGETS:
                for choice in ('full','visual'):
                    producer.run_operations.reset_mock();producer.run_operations.return_value=True
                    phase='SATURDAY' if number in ('3003','3004') or (number=='3002' and choice=='full') else None
                    self.assertTrue(runner.dispatch(Path('.'),number,2026,8,phase,visual_mode=choice))
                    self.assertEqual(producer.run_operations.call_args_list,expected_manual_calls(number,choice,phase))
            for number in ('2001','2002','2003','2004','2005'):
                producer.run_operations.reset_mock()
                runner.dispatch(Path('.'),number,2026,8,'SATURDAY' if number in ('2004','2005') else None)
                args=producer.run_operations.call_args
                self.assertEqual(args.args,([number],2026,8));self.assertNotIn('visual_mode',args.kwargs)
                self.assertIs(args.kwargs['include_visual_followups'],False)
    def test_closed_fixed_phase_rejected_by_existing_producer_gate(self):
        producer=Mock();profiles=SimpleNamespace(producer_lock=lambda project:nullcontext())
        phases=SimpleNamespace(require_open=Mock(side_effect=ValueError('FIXTURE closed phase')))
        with patch.dict(sys.modules,{'main':producer,'player_profiles.execution':profiles,'weekly_injury_reports.report_phases':phases}),patch.object(runner,'writer_state'),patch.object(runner,'publication_state'):
            with self.assertRaises(ValueError):runner.dispatch(Path('.'),'3004',2026,8,'SATURDAY',visual_mode='visual')
            producer.run_operations.assert_not_called()
            with self.assertRaises(ValueError):runner.dispatch(Path('.'),'2005',2026,8,'ON_DEMAND')
            with self.assertRaises(ValueError):runner.dispatch(Path('.'),'3001',2026,8)

class ProducerPlanTests(unittest.TestCase):
    def test_saved_main_selective_plans_and_default_scheduled_sibling_failure(self):
        from datetime import datetime,timezone
        phases=SimpleNamespace(phase_clock=lambda:datetime(2026,10,31,22,tzinfo=timezone.utc),phase_status=lambda *a,**k:{'wednesday':'OPEN','saturday':'OPEN'},require_open=lambda s,w,p=None,**k:(p or 'SATURDAY',None),describe=lambda *a,**k:'Fixture phase')
        rankings=SimpleNamespace(active=Mock(return_value={}))
        path=saved_producer_main()
        spec=importlib.util.spec_from_file_location('saved_producer_entrypoint',path);producer=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,{'saved_producer_entrypoint':producer,'weekly_injury_reports.report_phases':phases,'weekly_consensus_rankings.public_library':rankings}):
            spec.loader.exec_module(producer)
            keys={op.legacy_id or op.id:op.id for op in producer.OPERATION_REGISTRY.values()}
            for number in TARGETS:
                for choice in ('full','visual'):
                    calls=[]
                    registry={key:replace(value,runner=lambda s,w,key=key:(calls.append(keys[key]) or True)) for key,value in producer.PROCESS_REGISTRY.items()}
                    with redirect_stdout(io.StringIO()),patch('builtins.input',side_effect=AssertionError('No interactive operation permitted')):
                        self.assertTrue(producer.run_operations(list(runner.manual_visual_plan(number,choice)[1]),2026,8,registry=registry,report_phase='SATURDAY',include_visual_followups=False))
                    self.assertEqual(calls,list(runner.manual_visual_plan(number,choice)[1]))
            # Real copied 2005 phase/wording substitution remains active with selective execution.
            enrich=Mock(return_value=True);fallback=object()
            modules={'weekly_injury_reports.narrative_enrichment':SimpleNamespace(enrich_saved=enrich),
                     'weekly_injury_reports.injury_reports':SimpleNamespace(lock=lambda root:nullcontext()),
                     'hq_data_execution':SimpleNamespace(FallbackWording=lambda:fallback)}
            for phase in ('WEDNESDAY','SATURDAY'):
                enrich.reset_mock()
                with patch.dict(sys.modules,modules),redirect_stdout(io.StringIO()):
                    self.assertTrue(producer.run_operations(['2005'],2026,9,report_phase=phase,
                        use_ollama=False,include_visual_followups=False))
                self.assertEqual(enrich.call_args.args,(2026,9))
                self.assertEqual(enrich.call_args.kwargs['phase'],phase)
                self.assertIs(enrich.call_args.kwargs['provider'],fallback)
            calls=[]
            registry={key:replace(value,runner=lambda s,w,key=key:(calls.append(keys[key]) or keys[key]!='3003')) for key,value in producer.PROCESS_REGISTRY.items()}
            with redirect_stdout(io.StringIO()),patch('builtins.input',side_effect=AssertionError('No prompt')):
                self.assertFalse(producer.run_operations(['2003','2004','2005'],2026,8,registry=registry,report_phase='SATURDAY'))
            self.assertEqual(calls,['2003','3001','2004','2005','3003','3004'])
            calls=[]
            registry={key:replace(value,runner=lambda s,w,key=key:(calls.append(keys[key]) or keys[key]!='2003')) for key,value in producer.PROCESS_REGISTRY.items()}
            with redirect_stdout(io.StringIO()),patch('builtins.input',side_effect=AssertionError('No prompt')):
                self.assertFalse(producer.run_operations(['2003','2004','2005'],2026,8,registry=registry,report_phase='SATURDAY'))
            self.assertEqual(calls,['2003'])

class ManualUIRoutingTests(BoardFixture):
    def test_manual_dialog_choices_route_correctly_and_cancel_does_nothing(self):
        root=tk.Tk();root.withdraw();executor=ThreadPoolExecutor(max_workers=1)
        app=Mock(root=root,app=self.app,controller=self.controller);app.view_reader.executor=executor
        self.controller.submit_visual=Mock(return_value=123)
        board=OperationsBoard(app);board.open_details=Mock()
        try:
            for number,identifier in TARGETS.items():
                for choice in ('full','visual'):
                    for phase in runner.MANUAL_INJURY_PHASES if number in ('3003','3004') or (number=='3002' and choice=='full') else (None,):
                        self.controller.submit_visual.reset_mock()
                        with patch('mini_hq.operations_ui.VisualRunChoice',return_value=SimpleNamespace(result=dict(choice=choice,phase=phase))),patch('mini_hq.operations_ui.InjuryPhase') as old_phase,patch('mini_hq.operations_ui.messagebox.askyesno',return_value=True) as confirm:
                            board.run_operation(identifier)
                            wait_for(root,lambda:self.controller.submit_visual.called and board.pending_submit is None)
                            args=self.controller.submit_visual.call_args.args
                            self.assertEqual(args[:2],(identifier,choice));self.assertTrue(args[2]['production_confirmed'])
                            if number in ('3003','3004'):self.assertEqual(args[2]['phase'],phase)
                            old_phase.assert_not_called()
                            self.assertIn(' -> '.join(runner.manual_visual_plan(number,choice)[1]),confirm.call_args.args[1])
            self.controller.submit_visual.reset_mock()
            with patch('mini_hq.operations_ui.VisualRunChoice',return_value=SimpleNamespace(result=None)):
                board.run_operation(PENDING_ID)
            self.controller.submit_visual.assert_not_called()
        finally:
            executor.shutdown(wait=True);board.close();root.update_idletasks();root.destroy()


class AdapterCommandTests(BoardFixture):
    def test_visual_mode_flag_and_manual_phase_forwarding_and_existing_automatic_command(self):
        interpreter=self.directory/'python_fixture.exe';interpreter.write_bytes(b'fixture')
        app=dict(self.app,source_interpreter=str(interpreter))
        adapter=OperationAdapter(app,self.directory/'state')
        commands=[]
        def spawn(command,**kwargs):
            commands.append(command)
            return SimpleNamespace(pid=123,stdout=io.BytesIO(b'fixture stdout'),stderr=io.BytesIO(b''),wait=lambda:0)
        with patch('mini_hq.subprocess_adapter.subprocess.Popen',side_effect=spawn):
            adapter.execute('3003',dict(season=2026,week=8,phase='SATURDAY',manual_run=True,visual_mode='full',occurrence='manual'),900)
            self.assertEqual(commands[-1][commands[-1].index('--visual-mode')+1],'full')
            self.assertEqual(commands[-1][commands[-1].index('--phase')+1],'SATURDAY')
            self.assertNotIn('--occurrence',commands[-1])
            adapter.execute('2003',dict(season=2026,week=8,occurrence='scheduled'),901)
            self.assertNotIn('--visual-mode',commands[-1]);self.assertIn('--occurrence',commands[-1])


class DynamicPhaseTests(BoardFixture):
    def test_eastern_weekday_defaults_include_examples_and_utc_boundaries(self):
        from zoneinfo import ZoneInfo
        eastern=ZoneInfo('America/New_York')
        for day in range(2,9):
            for hour in (13,16):
                now=datetime(2026,11,day,hour,tzinfo=eastern)
                expected={2:'WEDNESDAY',5:'SATURDAY'}.get(now.weekday(),'ON_DEMAND')
                self.assertEqual(default_manual_injury_phase(now),expected)
        self.assertEqual(default_manual_injury_phase(datetime.fromisoformat('2026-11-05T00:30:00+00:00')),'WEDNESDAY')
        self.assertEqual(default_manual_injury_phase(datetime.fromisoformat('2026-11-08T00:30:00+00:00')),'SATURDAY')
        self.assertEqual(default_manual_injury_phase(datetime.fromisoformat('2026-11-02T00:30:00+00:00')),'ON_DEMAND')

    def test_existing_choice_dialog_shows_default_and_allows_explicit_override(self):
        root=tk.Tk();root.withdraw()
        try:
            for number in ('3003','3004'):
                for default in runner.MANUAL_INJURY_PHASES:
                    dialog=VisualRunChoice.__new__(VisualRunChoice)
                    tk.Toplevel.__init__(dialog,root);dialog.number=number
                    try:
                        with patch('mini_hq.operations_ui.default_manual_injury_phase',return_value=default):dialog.body(dialog)
                        self.assertEqual(dialog.phase.get(),default)
                        self.assertNotIn('not available',dialog.phase_note.cget('text'))
                        for choice in ('full','visual'):
                            for override in runner.MANUAL_INJURY_PHASES:
                                dialog.choice.set(choice);dialog.phase.set(override)
                                self.assertTrue(dialog.validate());dialog.apply()
                                self.assertEqual(dialog.result,dict(choice=choice,phase=override))
                    finally:dialog.destroy()
        finally:root.update_idletasks();root.destroy()

    def test_both_modes_forward_selected_phase_through_admission_adapter_and_cli(self):
        interpreter=self.directory/'python_fixture.exe';interpreter.write_bytes(b'fixture')
        adapter=OperationAdapter(dict(self.app,source_interpreter=str(interpreter)),self.directory/'state')
        commands=[]
        def spawn(command,**kwargs):
            commands.append(command)
            return SimpleNamespace(pid=123,stdout=io.BytesIO(b'fixture'),stderr=io.BytesIO(b''),wait=lambda:0)
        previous=Path.cwd()
        try:
            for number in ('3003','3004'):
                for choice in ('full','visual'):
                    for phase in runner.MANUAL_INJURY_PHASES:
                        run_id=self.controller.submit_visual(TARGETS[number],choice,dict(season=2026,week=8,phase=phase,production_confirmed=True))
                        params=json.loads(self.store.run(run_id)['parameters'])
                        self.assertEqual(params['phase'],phase)
                        with patch('mini_hq.subprocess_adapter.subprocess.Popen',side_effect=spawn):adapter.execute(number,params,run_id)
                        command=commands[-1];self.assertEqual(command[command.index('--phase')+1],phase)
                        with patch.object(sys,'argv',['operation_runner.py',*command[command.index('--project'):]]),patch.object(runner,'producer_lease',return_value=nullcontext()),patch.object(runner,'dispatch',return_value=True) as dispatch:
                            self.assertEqual(runner.main(),0)
                            self.assertEqual(dispatch.call_args.args[1:5],(number,2026,8,phase))
                        self.assertEqual(dispatch.call_args.args[8],choice)
                        self.store.transition(run_id,'SUCCESS','FIXTURE complete')
        finally:os.chdir(previous)

    def test_completed_same_day_run_does_not_block_next_request_in_either_mode(self):
        from zoneinfo import ZoneInfo
        eastern=ZoneInfo('America/New_York')
        before={name:self.store.rows('SELECT * FROM '+name) for name in ('operation_schedules','schedules','background_settings')}
        for phase,day in (('WEDNESDAY',4),('SATURDAY',7)):
            for number in ('3003','3004'):
                for choice in ('full','visual'):
                    self.controller.clock=lambda:datetime(2026,11,day,13,tzinfo=eastern)
                    params=dict(season=2026,week=9,phase=phase,production_confirmed=True)
                    first=self.controller.submit_visual(TARGETS[number],choice,params)
                    self.assertEqual(self.controller.submit_visual(TARGETS[number],choice,params),first)
                    self.store.transition(first,'SUCCESS','FIXTURE complete')
                    self.controller.clock=lambda:datetime(2026,11,day,16,tzinfo=eastern)
                    second=self.controller.submit_visual(TARGETS[number],choice,params)
                    self.assertNotEqual(first,second)
                    self.assertEqual(json.loads(self.store.run(second)['parameters'])['phase'],phase)
                    self.store.transition(second,'SUCCESS','FIXTURE complete')
        self.assertEqual(before,{name:self.store.rows('SELECT * FROM '+name) for name in before})

    def test_all_injury_phases_invoke_producer_in_both_modes(self):
        producer=Mock();producer.run_operations.return_value=True
        marker_producer(producer)
        producer.AUTOMATIC_REPORTS={'2005':('3003','3004')}
        session=object();factory=Mock(return_value=session)
        phases=SimpleNamespace(require_open=Mock())
        profiles=SimpleNamespace(producer_lock=lambda project:nullcontext())
        modules={'main':producer,'player_profiles.execution':profiles,'weekly_injury_reports.report_phases':phases,
                 'weekly_injury_reports.on_demand':SimpleNamespace(OnDemandSession=factory)}
        with patch.dict(sys.modules,modules),patch.object(runner,'writer_state'),patch.object(runner,'publication_state'):
            for number in ('3003','3004'):
                for choice in ('full','visual'):
                    for phase in runner.MANUAL_INJURY_PHASES:
                        producer.run_operations.reset_mock();factory.reset_mock();phases.require_open.reset_mock()
                        self.assertTrue(runner.dispatch(self.directory,number,2026,8,phase,visual_mode=choice))
                        choices=list(runner.manual_visual_plan(number,choice)[0]);options={}
                        if phase=='ON_DEMAND':
                            options['injury_session']=session
                            factory.assert_called_once_with(2026,8,root=self.directory/'weekly_injury_reports')
                            phases.require_open.assert_not_called()
                        else:
                            factory.assert_not_called()
                            phases.require_open.assert_called_once_with(2026,8,phase,root=self.directory/'weekly_injury_reports')
                        self.assertEqual(producer.run_operations.call_args_list,
                            expected_manual_calls(number,choice,phase,session if phase=='ON_DEMAND' else None))
            producer.run_operations.return_value=False
            self.assertFalse(runner.dispatch(self.directory,'3004',2026,8,'ON_DEMAND',visual_mode='visual'))

    def test_on_demand_uses_saved_installed_producer_selection_and_session_api(self):
        phase_api=SimpleNamespace(phase_clock=lambda:NOW,phase_status=Mock(side_effect=AssertionError('No fixed phase window for ON_DEMAND')),
                                  require_open=Mock(side_effect=AssertionError('No fixed gate')),describe=lambda *a,**k:'Fixture')
        profiles=SimpleNamespace(producer_lock=lambda project:nullcontext())
        session=Mock();factory=Mock(return_value=session)
        path=saved_producer_main()
        spec=importlib.util.spec_from_file_location('saved_on_demand_producer',path);producer=importlib.util.module_from_spec(spec)
        modules={'saved_on_demand_producer':producer,'main':producer,'player_profiles.execution':profiles,
                 'weekly_injury_reports.report_phases':phase_api,'weekly_injury_reports.on_demand':SimpleNamespace(OnDemandSession=factory)}
        with patch.dict(sys.modules,modules),patch.object(runner,'writer_state'),patch.object(runner,'publication_state'),redirect_stdout(io.StringIO()),patch('builtins.input',side_effect=AssertionError('No interactive approval')):
            spec.loader.exec_module(producer)
            keys={op.legacy_id or op.id:op.id for op in producer.OPERATION_REGISTRY.values()}
            for number in ('3003','3004'):
                for choice in ('full','visual'):
                    calls=[];session.reset_mock()
                    session.action.side_effect=lambda key:(calls.append({'3':'2004','4':'2005','5':'3003','6':'3004'}[key]) or True)
                    registry={key:replace(value,runner=lambda s,w,key=key:(calls.append(keys[key]) or True)) for key,value in producer.PROCESS_REGISTRY.items()}
                    with patch.object(producer,'PROCESS_REGISTRY',registry):
                        self.assertTrue(runner.dispatch(self.directory,number,2026,8,'ON_DEMAND',visual_mode=choice))
                    self.assertEqual(calls,list(runner.manual_visual_plan(number,choice)[1]))
                    self.assertEqual(session.action.call_args_list,([unittest.mock.call('3'),unittest.mock.call('4')] if choice=='full' else [])+[unittest.mock.call('5' if number=='3003' else '6')])
            phase_api.require_open.assert_not_called();phase_api.phase_status.assert_not_called()
