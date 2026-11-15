"""Focused manual reuse fixtures: no real producer, network, UI or production DB."""
import ast
from contextlib import ExitStack, contextmanager, nullcontext, redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_operations_board import BoardFixture
from mini_hq.config import ROOT
from mini_hq import operation_runner as runner
from mini_hq.department_catalog import PENDING_ID, display_number
from mini_hq.monitoring import completed_execution
from mini_hq.subprocess_adapter import OperationAdapter

REAL_REFERENCES=runner.producer_references

WORK=ROOT.parent if ROOT.name=='stage' else ROOT/'runtime/full_pipeline_reuse_2026_11_02'
NOW=datetime(2026,11,2,20,tzinfo=timezone.utc)
TARGETS={'3001':'build_consensus_rankings','3002':PENDING_ID,
         '3003':'render_afc_west_injuries','3004':'render_all_team_injuries'}


def extracted(path,names,namespace):
    tree=ast.parse(path.read_text(encoding='utf-8'))
    nodes=[n for n in tree.body if
        isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n.name in names or
        isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in names for t in n.targets)]
    exec(compile(ast.Module(body=nodes,type_ignores=[]),str(path),'exec'),namespace)
    return namespace


class PipelineTests(BoardFixture):
    def setUp(self):
        super().setUp()
        self.now=NOW;self.calls=[];self.entry_calls=[];self.fail=set()
        self.generations={n:0 for n in ('2001','2003','2004','2005')}
        self.controller.clock=lambda:self.now
        namespace=dict(re=re,Operation=lambda *a:SimpleNamespace(
            id=a[0],key=a[1],department=a[2],priority=a[3],legacy_id=a[4]),
            MENU_EXIT_OPTION='0',EXIT_OPTION='15',_ACTIVE_REPORT_PHASE=None)
        extracted(WORK/'fixtures/producer_main.py',{
            'OPERATION_REGISTRY','LEGACY_TO_OPERATION','AUTOMATIC_REPORTS','parse_operation_selection',
            'run_operations','_run_processes','show_execution_plan'},namespace)
        self.producer=SimpleNamespace(AUTOMATIC_REPORTS=namespace['AUTOMATIC_REPORTS'])
        def run_operations(choices,season,week,**options):
            self.entry_calls.append((list(choices),season,week,dict(options)))
            # Real producer selection, marker and failure handling; computational
            # callbacks are fixtures. Avoid importing the optional wording backend.
            options=dict(options,use_ollama=None)
            return namespace['run_operations'](choices,season,week,**options)
        self.producer.run_operations=run_operations
        registry={}
        for number,op in namespace['OPERATION_REGISTRY'].items():
            def execute(season,week,number=number):
                self.calls.append((number,season,week));self.now+=timedelta(seconds=1)
                if number in self.fail:return False
                if number in self.generations:self.generations[number]+=1
                return True
            registry[op.legacy_id or op.id]=SimpleNamespace(id=op.legacy_id or op.id,
                name=number+' fixture',project='Fixture',process_type='Fixture',runner=execute)
        namespace['PROCESS_REGISTRY']=registry
        self.registry=registry
        self.session_factory=Mock(side_effect=lambda *a,**kw:SimpleNamespace(freeze=Mock()))
        self.require_open=Mock(return_value=('SATURDAY',None))
        self.stack=ExitStack()
        self.refresh_choice=self.stack.enter_context(patch.object(runner,'refresh_again',return_value=False))
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(sys.modules,{
            'main':self.producer,'player_profiles.execution':SimpleNamespace(producer_lock=lambda project:nullcontext()),
            'weekly_injury_reports.report_phases':SimpleNamespace(require_open=self.require_open),
            'weekly_injury_reports.on_demand':SimpleNamespace(OnDemandSession=self.session_factory)}))
        self.stack.enter_context(patch.object(runner,'writer_state'))
        self.stack.enter_context(patch.object(runner,'publication_state'))
        self.stack.enter_context(patch.object(runner,'utcnow',side_effect=lambda:self.now))
        self.stack.enter_context(patch.object(runner,'producer_references',side_effect=self.references))
        self.controller.launcher.busy=Mock(return_value=False)
        self.controller.launcher.execute=Mock(side_effect=self.launch)

    def references(self,project,number,season,week,session=None):
        if number=='2005':
            return {n:self.generations[n] for n in ('2001','2003','2004')}
        return {'generation':self.generations[number]}

    def launch(self,number,parameters,run_id,progress):
        start=self.now
        path=self.directory/'state/logs'/f'fixture_{run_id}.stdout.log'
        stream=io.StringIO();output=runner.StepOutput(stream);evidence={}
        progress('Fixture child started',dict(started_at=start.isoformat(),stdout_path=str(path)))
        error=None
        try:
            with redirect_stdout(output):
                output.context=dict(season=parameters['season'],week=parameters['week'],phase=parameters.get('phase'))
                success=runner.dispatch(Path(self.app['source_project']),number,parameters['season'],parameters['week'],
                    parameters.get('phase'),parameters.get('use_ollama',False),visual_mode=parameters.get('visual_mode'),
                    history=parameters.get('reuse_history'),output=output,evidence=evidence)
        except Exception as exc:
            success=False;error=str(exc)
        path.write_text(stream.getvalue(),encoding='utf-8')
        return dict(launcher='subprocess',exit_code=0 if success else 1,
            execution_state='completed' if success else 'failed',error=error,
            producer_steps=output.steps,reused_operations=evidence.get('reused',[]),
            execution=dict(started_at=start.isoformat(),finished_at=self.now.isoformat(),
                elapsed_seconds=(self.now-start).total_seconds(),stdout_path=str(path)))

    def execute(self,number='3003',mode='full',phase='ON_DEMAND',week=8):
        params=dict(season=2026,week=week,production_confirmed=True)
        if number in ('3003','3004') or (number=='3002' and mode=='full'):params['phase']=phase
        run_id=self.controller.submit_visual(TARGETS[number],mode,params)
        run=self.store.run(run_id);parameters=json.loads(run['parameters'])
        self.controller._advance_operation(run,parameters)
        self.controller.production_jobs[run_id].result(timeout=5)
        self.controller._advance_operation(self.store.run(run_id),parameters)
        return self.store.run(run_id)

    def data_rows(self,number):
        op=next(op for op in self.operations if display_number(op)==number)
        return self.store.rows("SELECT * FROM runs WHERE operation_id=? AND mode='real' ORDER BY id",(op['id'],))

    def seed_success(self,number,age=timedelta(hours=1),phase='ON_DEMAND',week=8,season=2026,**fields):
        op=next(op for op in self.operations if display_number(op)==number)
        report=week
        params=dict(season=season,week=report,phase=phase if number in ('2004','2005') else None)
        completed=self.now-age
        result=dict(launcher='subprocess',exit_code=0,execution_state='completed',
            producer_inputs=self.references(None,number,season,report),
            execution=dict(started_at=(completed-timedelta(seconds=1)).isoformat(),finished_at=completed.isoformat(),elapsed_seconds=1))
        result.update(fields)
        run_id=self.store.enqueue_operation(op,params,'fixture:'+number+':'+str(len(self.data_rows(number))),'manual')
        self.store.transition(run_id,'SUCCESS','Fixture success',result=result)
        self.store.execute("UPDATE runs SET started_at=?,ended_at=? WHERE id=?",
            ((completed-timedelta(seconds=1)).isoformat(),completed.isoformat(),run_id))
        return run_id

    def seed_all(self,**overrides):
        return {n:self.seed_success(n,**overrides.get(n,{})) for n in self.generations}

    def test_all_four_cold_orders_include_only_upstreams_and_selected_visual(self):
        expected={'3001':['2001','2003','3001'],'3002':['2001','2003','2004','3002'],
            '3003':['2001','2003','2004','2005','3003'],
            '3004':['2003','2004','2005','3004']}
        for number in TARGETS:
            # Different target week prevents reuse between these requests.
            week=4+int(number[-1]);self.calls.clear()
            run=self.execute(number,week=week)
            self.assertEqual(run['state'],'SUCCESS')
            self.assertEqual([n for n,s,w in self.calls],expected[number])
            self.assertEqual(len([n for n,s,w in self.calls if n==number]),1)
            self.assertTrue(all(w==week for n,s,w in self.calls))
            steps=json.loads(run['result'])['producer_steps']
            self.assertEqual([s['number'] for s in steps],[n for n in expected[number] if n.startswith('200')])

    def test_week9_all_modes_capture_real_saved_producer_week_conversion(self):
        """Execute copied entry-point functions; all writers/processes are doubles."""
        from dataclasses import dataclass
        common=extracted(WORK/'fixtures/injury_common.py',{'WeekContext'},dict(dataclass=dataclass))
        process=Mock(return_value=SimpleNamespace(returncode=0))
        namespace=dict(os=os,PROJECT_FOLDER=Path(self.app['source_project']),sys=SimpleNamespace(executable='fixture'),
            subprocess=SimpleNamespace(run=process,CalledProcessError=RuntimeError),
            check_scripts=lambda paths:True,phase_clock=lambda:self.now)
        extracted(WORK/'fixtures/producer_main.py',{'refresh_fantasy_data','build_weekly_fantasy_charts'},namespace)
        refresh=Mock(return_value=dict(complete=True,folder='fixture'))
        for key,function in [('1','refresh_fantasy_data'),('3002','build_weekly_fantasy_charts')]:
            original=self.registry[key].runner
            self.registry[key].runner=lambda s,w,fn=namespace[function],original=original:original(s,w) and fn(s,w)
        captured=[]
        expected={'3001':['2001','2003','3001'],'3002':['2001','2003','2004','3002'],
            '3003':['2001','2003','2004','2005','3003'],
            '3004':['2003','2004','2005','3004']}
        modules={'weekly_injury_reports':SimpleNamespace(WeekContext=common['WeekContext']),
                 'weekly_performance.workflow':SimpleNamespace(refresh_week=refresh)}
        with patch.dict(sys.modules,modules):
            for mode in ('full','visual'):
                for number in TARGETS:
                    with self.subTest(number=number,mode=mode):
                        # Force cold inputs for each matrix case, using the existing identity predicate.
                        for n in self.generations:self.generations[n]+=1
                        self.calls.clear();self.entry_calls.clear();refresh.reset_mock();process.reset_mock()
                        run=self.execute(number,mode,week=9)
                        self.assertEqual(run['state'],'SUCCESS',run.get('error'))
                        self.assertEqual([n for n,s,w in self.calls],expected[number] if mode=='full' else [number])
                        self.assertTrue(all((s,w)==(2026,9) for n,s,w in self.calls))
                        self.assertTrue(all(call[2]==9 for call in self.entry_calls))
                        for call in self.entry_calls:
                            if mode=='full':self.assertIs(call[3]['include_visual_followups'],False)
                            else:self.assertIs(call[3]['include_visual_followups'],False)
                        if mode=='full' and '2001' in expected[number]:refresh.assert_called_once_with(2026,8,project=Path(self.app['source_project']))
                        else:refresh.assert_not_called()
                        command=process.call_args.args[0] if process.called else None
                        if number=='3002':
                            process.assert_called_once()
                            self.assertEqual(process.call_args.kwargs['env']['PYTHONPATH'].split(os.pathsep)[0],str(Path(self.app['source_project'])))
                            for flag,value in [('--week','8'),('--depth-report-week','9'),('--injury-report-week','9')]:
                                self.assertEqual(command[command.index(flag)+1],value)
                        else:process.assert_not_called()
                        captured.append(dict(number=number,mode=mode,entry_calls=self.entry_calls[:],
                            operation_calls=self.calls[:],weekly_refresh=refresh.call_args.args if refresh.called else None,
                            chart_command=command))
        # Retained simulated arguments only; no producer operation has run.
        (WORK/'week9_captured_arguments.json').write_text(json.dumps(captured,indent=2,default=str),encoding='utf-8')

    def test_week9_reuse_rejects_old_week10_weekly_and_accepts_matching_week9(self):
        wrong=self.seed_success('2001',week=10)
        self.seed_success('2003',week=9)
        first=self.execute('3001',week=9)
        self.assertEqual(first['state'],'SUCCESS')
        self.assertEqual(self.calls,[('2001',2026,9),('3001',2026,9)])
        self.assertNotIn(wrong,[item['run_id'] for item in json.loads(first['result'])['reused_operations']])
        self.calls.clear();second=self.execute('3002',week=9)
        self.assertEqual(self.calls,[('2004',2026,9),('3002',2026,9)])
        self.assertEqual([item['number'] for item in json.loads(second['result'])['reused_operations']],['2001','2003'])

    def test_historical_chart_context_keeps_recorded_producer_week(self):
        from mini_hq.board_visuals import visual_view
        from mini_hq.department_catalog import manual_visual_operation
        self.execute('3002',week=9)
        charts=next(row for row in self.payload(parameters=dict(season=2026,week=9))['rows'] if row['operation_id']==PENDING_ID)
        record=dict(charts['visual_records'][0])
        parent=dict(record['parent_run']);params=json.loads(parent['parameters'])
        params['visual_number']='3001'
        params['week']=8  # Request attribution remains the recorded reporting week.
        params.pop('resolved_period',None)
        parent['parameters']=json.dumps(params);record['parent_run']=parent
        view=visual_view(record,manual_visual_operation(self.operations,PENDING_ID),self.operations,self.app,self.now,True)
        self.assertEqual((view['reporting_week'],view['completed_game_week']),(8,7))

    def test_repeat_reuses_upstream_without_counting_and_always_executes_selected_visual(self):
        self.execute();before={n:len(self.data_rows(n)) for n in self.generations}
        for number in ('3003','3004'):
            self.calls.clear();run=self.execute(number)
            self.assertEqual([n for n,s,w in self.calls],[number])
            self.assertEqual(len(json.loads(run['result'])['reused_operations']),4 if number=='3003' else 3)
            self.assertEqual({n:len(self.data_rows(n)) for n in self.generations},before)

    def test_no_reuses_each_eligible_success_without_counts_for_selected_week(self):
        ids={n:self.seed_success(n,week=9) for n in self.generations}
        before={n:len(self.data_rows(n)) for n in self.generations}
        run=self.execute('3003',week=9)
        self.assertEqual(run['state'],'SUCCESS');self.assertEqual(self.calls,[('3003',2026,9)])
        self.assertEqual([c.args[0]['number'] for c in self.refresh_choice.call_args_list],list(self.generations))
        self.assertTrue(all((c.args[0]['season'],c.args[0]['week'])==(2026,9) for c in self.refresh_choice.call_args_list))
        self.assertEqual({n:len(self.data_rows(n)) for n in self.generations},before)
        self.assertEqual({v['number']:v['run_id'] for v in json.loads(run['result'])['reused_operations']},ids)

    def test_yes_can_rerun_each_eligible_data_operation_and_counts_actual_calls_once(self):
        for index,target in enumerate(self.generations):
            week=5+index
            for n in self.generations:self.seed_success(n,week=week)
            before={n:len(self.data_rows(n)) for n in self.generations}
            self.calls.clear();self.refresh_choice.reset_mock()
            self.refresh_choice.side_effect=lambda old,target=target:old['number']==target
            run=self.execute('3003',week=week)
            self.assertEqual(run['state'],'SUCCESS')
            self.assertIn((target,2026,week),self.calls)
            self.assertEqual(sum(n=='3003' for n,s,w in self.calls),1)
            self.assertTrue(all((s,w)==(2026,week) for n,s,w in self.calls))
            self.assertTrue(all(c.args[0]['week']==week for c in self.refresh_choice.call_args_list))
            for n in self.generations:
                self.assertEqual(len(self.data_rows(n)),before[n]+sum(call[0]==n for call in self.calls))

    def test_failed_expired_incomplete_or_wrong_period_success_does_not_prompt(self):
        self.seed_success('2001',week=9,age=timedelta(hours=12))
        self.seed_success('2003',week=9,execution_state='failed',exit_code=1)
        self.seed_success('2004',week=9,execution_state='running',exit_code=None)
        self.seed_success('2005',week=8)
        run=self.execute('3003',week=9)
        self.assertEqual(run['state'],'SUCCESS');self.refresh_choice.assert_not_called()
        self.assertEqual([n for n,s,w in self.calls],['2001','2003','2004','2005','3003'])

    def test_yes_intake_invalidates_old_enrichment_instead_of_prompting_for_it(self):
        for n in self.generations:self.seed_success(n,week=9)
        self.refresh_choice.side_effect=lambda old:old['number']=='2004'
        run=self.execute('3003',week=9)
        self.assertEqual(run['state'],'SUCCESS')
        self.assertEqual(self.calls,[(n,2026,9) for n in ('2004','2005','3003')])
        self.assertEqual([c.args[0]['number'] for c in self.refresh_choice.call_args_list],['2001','2003','2004'])
        self.assertEqual(len(self.data_rows('2003')),1)  # Compatible rankings are reused.

    def test_no_after_twelve_hour_expiry_runs_normally_using_existing_predicate(self):
        self.seed_success('2001',week=9,age=timedelta(hours=11,minutes=59))
        def wait_then_no(old):self.now+=timedelta(minutes=2);return False
        self.refresh_choice.side_effect=wait_then_no
        run=self.execute('3001',week=9)
        self.assertEqual(run['state'],'SUCCESS');self.refresh_choice.assert_called_once()
        self.assertEqual(self.calls,[(n,2026,9) for n in ('2001','2003','3001')])
        self.assertEqual(len(self.data_rows('2001')),2)
        self.assertEqual(json.loads(run['result'])['reused_operations'],[])

    def test_no_after_inputs_advance_does_not_reuse_incompatible_result(self):
        self.seed_success('2001',week=9)
        def advance_then_no(old):self.generations['2001']+=1;return False
        self.refresh_choice.side_effect=advance_then_no
        run=self.execute('3001',week=9)
        self.assertEqual(run['state'],'SUCCESS');self.refresh_choice.assert_called_once()
        self.assertEqual(self.calls,[(n,2026,9) for n in ('2001','2003','3001')])

    def test_intake_expiring_during_enrichment_question_keeps_six_hour_requirement(self):
        self.seed_success('2003',week=9)
        self.seed_success('2004',week=9,age=timedelta(hours=5,minutes=30))
        self.seed_success('2005',week=9)
        def answer(old):
            if old['number']=='2005':self.now+=timedelta(hours=1)
            return False
        self.refresh_choice.side_effect=answer
        run=self.execute('3004',week=9)
        self.assertEqual(run['state'],'SUCCESS')
        self.assertEqual(self.calls,[(n,2026,9) for n in ('2004','2005','3004')])
        self.assertEqual([c.args[0]['number'] for c in self.refresh_choice.call_args_list],['2003','2004','2005'])
        self.assertEqual([item['number'] for item in json.loads(run['result'])['reused_operations']],['2003'])
        self.assertEqual(len(self.data_rows('2004')),2);self.assertEqual(len(self.data_rows('2005')),2)

    def test_3002_never_invokes_2005_even_if_enrichment_would_fail(self):
        self.fail.add('2005')
        run=self.execute('3002',week=9)
        self.assertEqual(run['state'],'SUCCESS')
        self.assertEqual(self.calls,[(n,2026,9) for n in ('2001','2003','2004','3002')])
        self.assertEqual(self.data_rows('2005'),[])
        self.refresh_choice.assert_not_called()

    def test_missing_saved_canonical_rankings_still_fails_2005_in_3004(self):
        namespace=dict(ROOT=Path('unused'),OnDemandInputError=ValueError)
        extracted(WORK/'fixtures/producer_on_demand.py',{'OnDemandSession'},namespace)
        cls=namespace['OnDemandSession']
        def missing_rankings(season,week):
            self.calls.append(('2005',season,week))
            session=object.__new__(cls);session.root=Path(self.app['source_project'])/'weekly_injury_reports'
            session.season=season;session.week=week;session.bundles={}
            session.freeze()  # Copied producer code rejects the absent canonical CSV before any work.
        self.registry['4'].runner=missing_rankings
        for number,week in (('3004',8),):
            self.calls.clear();run=self.execute(number,week=week)
            self.assertEqual(run['state'],'FAILED')
            self.assertEqual([n for n,s,w in self.calls],['2003','2004','2005'])
            result=json.loads(run['result'])
            text=Path(result['execution']['stdout_path']).read_text(encoding='utf-8')
            self.assertIn(f'Missing mandatory canonical 2026 Week {week} consensus',text)
            self.assertEqual(self.data_rows('2005')[-1]['state'],'FAILED')
            self.assertEqual(self.data_rows('2003')[-1]['state'],'SUCCESS')

    def test_visual_only_never_asks_a_data_refresh_question(self):
        self.seed_all()
        for number in TARGETS:
            self.calls.clear();run=self.execute(number,'visual')
            self.assertEqual(run['state'],'SUCCESS');self.assertEqual([n for n,s,w in self.calls],[number])
        self.refresh_choice.assert_not_called()

    def test_full_3002_reuses_2001_at_selected_reporting_week(self):
        self.seed_success('2001');run=self.execute('3002')
        self.assertEqual(run['state'],'SUCCESS')
        self.assertEqual(self.calls,[('2003',2026,8),('2004',2026,8),('3002',2026,8)])
        self.assertEqual(len(self.data_rows('2001')),1)

    def test_twelve_hour_boundary_changes_real_launches(self):
        self.seed_success('2001',age=timedelta(hours=12)-timedelta(microseconds=1))
        self.seed_success('2003',age=timedelta(hours=1))
        self.execute('3001');self.assertEqual([n for n,s,w in self.calls],['3001'])
        self.calls.clear();self.now=NOW+timedelta(microseconds=1)
        self.execute('3001');self.assertEqual([n for n,s,w in self.calls],['2001','3001'])
        self.assertEqual(len(self.data_rows('2001')),2)

    def test_twelve_hours_or_older_rankings_rerun(self):
        self.seed_success('2001')
        self.seed_success('2003',age=timedelta(hours=12,seconds=1))
        self.execute('3001');self.assertEqual([n for n,s,w in self.calls],['2003','3001'])

    def test_six_hour_intake_boundary_accepts_exactly_six_hours(self):
        self.seed_all(**{'2004':dict(age=timedelta(hours=6))})
        self.execute();self.assertEqual([n for n,s,w in self.calls],['3003'])

    def test_intake_over_six_hours_refreshes_and_invalidates_recent_2005(self):
        self.seed_all(**{'2004':dict(age=timedelta(hours=6,seconds=1))})
        self.execute();self.assertEqual([n for n,s,w in self.calls],['2004','2005','3003'])
        self.assertEqual(len(self.data_rows('2004')),2);self.assertEqual(len(self.data_rows('2005')),2)

    def test_reused_intake_expiring_before_2005_is_refreshed_once(self):
        self.seed_all(**{'2004':dict(age=timedelta(hours=6))})
        original=self.references;advanced=False
        def references(project,number,season,week,session=None):
            nonlocal advanced
            if number=='2005' and not advanced:self.now+=timedelta(seconds=1);advanced=True
            return original(project,number,season,week,session)
        with patch.object(runner,'producer_references',side_effect=references):run=self.execute()
        self.assertEqual(run['state'],'SUCCESS')
        self.assertEqual([n for n,s,w in self.calls],['2004','2005','3003'])
        self.assertNotIn('2004',[r['number'] for r in json.loads(run['result'])['reused_operations']])

    def test_cli_keeps_one_existing_lease_around_all_selected_operations(self):
        held=[];original=self.producer.run_operations
        @contextmanager
        def lease(path):
            held.append(True)
            try:yield
            finally:held.pop()
        def execute(*args,**kwargs):
            self.assertEqual(held,[True]);return original(*args,**kwargs)
        args=['operation_runner.py','--project',self.app['source_project'],'--operation','3003',
              '--season','2026','--week','8','--phase','ON_DEMAND','--visual-mode','full',
              '--lease',str(self.directory/'fixture.lease'),'--reuse-history','[]']
        stream=io.StringIO()
        with patch.object(runner,'producer_lease',lease),patch.object(sys,'argv',args),\
             patch.object(sys,'path',list(sys.path)),patch.object(runner.os,'chdir'),\
             patch.object(self.producer,'run_operations',side_effect=execute),redirect_stdout(stream):
            self.assertEqual(runner.main(),0)
        evidence=json.loads(next(line[len(runner.EVIDENCE_PREFIX):] for line in stream.getvalue().splitlines()
                                 if line.startswith(runner.EVIDENCE_PREFIX)))
        self.assertEqual([s['number'] for s in evidence['steps']],['2001','2003','2004','2005'])
        self.assertEqual([s['week'] for s in evidence['steps']],[8,8,8,8])
        self.assertTrue(all(s['state']=='OK' and s['inputs'] is not None for s in evidence['steps']))
        self.assertEqual(held,[])

    def test_new_intake_generation_invalidates_old_intake_and_enrichment(self):
        self.seed_all();self.generations['2004']+=1
        self.execute();self.assertEqual([n for n,s,w in self.calls],['2004','2005','3003'])

    def test_new_rankings_inputs_invalidate_enrichment(self):
        self.seed_all();self.generations['2003']+=1
        self.execute();self.assertEqual([n for n,s,w in self.calls],['2003','2005','3003'])

    def test_phase_mismatch_refreshes_both_injury_steps(self):
        self.seed_all();self.execute(phase='SATURDAY')
        self.assertEqual([n for n,s,w in self.calls],['2004','2005','3003'])
        self.require_open.assert_called_once()
        for n in ('2004','2005'):self.assertEqual(json.loads(self.data_rows(n)[-1]['parameters'])['phase'],'SATURDAY')

    def test_all_three_phases_pass_through_existing_entrypoint(self):
        for phase,week in zip(runner.MANUAL_INJURY_PHASES,(4,5,6)):
            self.entry_calls.clear();run=self.execute(phase=phase,week=week)
            self.assertEqual(run['state'],'SUCCESS')
            self.assertTrue(all(call[3]['report_phase']==phase for call in self.entry_calls))
        self.assertEqual(self.session_factory.call_count,1)

    def test_failed_and_incomplete_matching_attempts_are_never_reused(self):
        self.seed_success('2001',execution_state='failed',exit_code=1)
        self.seed_success('2003',execution_state='running',exit_code=None)
        self.execute('3001');self.assertEqual([n for n,s,w in self.calls],['2001','2003','3001'])

    def test_week_and_season_mismatches_are_not_reused(self):
        self.seed_success('2001',week=7);self.seed_success('2003',season=2025)
        self.execute('3001');self.assertEqual([n for n,s,w in self.calls],['2001','2003','3001'])

    def test_unbound_legacy_success_is_not_assumed_compatible(self):
        self.seed_success('2001',producer_inputs=None)
        self.execute('3002');self.assertEqual([n for n,s,w in self.calls],['2001','2003','2004','3002'])

    def test_newer_failed_intake_supersedes_older_matching_success(self):
        self.seed_all();bad=self.seed_success('2004',exit_code=1,execution_state='failed')
        self.store.execute("UPDATE runs SET state='FAILED' WHERE id=?",(bad,))
        self.execute();self.assertEqual([n for n,s,w in self.calls],['2004','2005','3003'])

    def test_data_success_survives_later_visual_failure_without_fake_exit_code(self):
        self.fail.add('3003');run=self.execute(phase='SATURDAY')
        self.assertEqual(run['state'],'FAILED')
        row=self.data_rows('2005')[0];result=json.loads(row['result'])
        self.assertEqual(row['state'],'SUCCESS');self.assertTrue(completed_execution(row))
        self.assertIsNone(result['exit_code']);self.assertEqual(result['process_exit_code'],1)
        self.assertEqual(result['producer_step_state'],'OK')
        self.calls.clear();self.fail.clear();self.execute('3004',phase='SATURDAY')
        self.assertEqual([n for n,s,w in self.calls],['3004'])

    def test_failed_upstream_is_counted_once_and_stops_downstream(self):
        self.fail.add('2001');run=self.execute('3001')
        self.assertEqual(run['state'],'FAILED');self.assertEqual([n for n,s,w in self.calls],['2001'])
        self.assertEqual(self.data_rows('2001')[0]['state'],'FAILED');self.assertEqual(self.data_rows('2003'),[])

    def test_started_step_without_completion_is_failed_and_not_reusable(self):
        def interrupted(*args,**options):
            print('[2001] Fixture [RUNNING]',flush=True)
            raise EOFError('Fixture interrupted step')
        with patch.object(self.producer,'run_operations',side_effect=interrupted):run=self.execute('3001')
        self.assertEqual(run['state'],'FAILED')
        row=self.data_rows('2001')[0]
        self.assertEqual(row['state'],'FAILED');self.assertFalse(completed_execution(row))
        self.assertEqual(json.loads(row['result'])['producer_step_state'],'RUNNING')
        self.assertFalse(any(old['success'] for old in self.controller._manual_reuse_history(
            dict(season=2026,week=8,visual_number='3001'))))

    def test_closed_fixed_phase_keeps_existing_gate_before_any_producer_execution(self):
        self.require_open.side_effect=ValueError('Fixture closed phase')
        run=self.execute(phase='SATURDAY')
        self.assertEqual(run['state'],'FAILED');self.assertEqual(self.calls,[])
        self.assertEqual(self.data_rows('2001'),[])

    def test_existing_board_history_last_ran_outcome_and_idempotent_tracking(self):
        run=self.execute();result=json.loads(run['result'])
        count=len(self.store.rows('SELECT id FROM runs'))
        self.controller._record_manual_upstream(run,result)
        self.assertEqual(len(self.store.rows('SELECT id FROM runs')),count)
        payload=self.payload(now=self.now,parameters=dict(season=2026,week=8),operation_id='refresh_injury_data')
        for number in self.generations:
            row=self.data_rows(number)[0];params=json.loads(row['parameters'])
            self.assertEqual(params['manual_pipeline_run_id'],run['id'])
            self.assertEqual(params['week'],8)
            board=next(r for r in payload['rows'] if r['display_number']==number)
            self.assertEqual(board['table']['status'],'Completed')
            self.assertEqual(board['table']['last_sort'],row['started_at'])
        self.assertEqual(payload['selected']['history']['runs'][0]['run_id'],self.data_rows('2004')[0]['id'])
        for number in TARGETS:
            visual=next(r for r in payload['rows'] if r['operation_id']==TARGETS[number])
            self.assertEqual(len(visual['visual_records']),1 if number=='3003' else 0)
        self.execute('3002');payload=self.payload(now=self.now,parameters=dict(season=2026,week=8))
        charts=next(r for r in payload['rows'] if r['operation_id']==PENDING_ID)
        from mini_hq.board_visuals import visual_view
        from mini_hq.department_catalog import manual_visual_operation
        view=visual_view(charts['visual_records'][0],manual_visual_operation(self.operations,PENDING_ID),self.operations,self.app,self.now,True)
        self.assertEqual(view['completed_game_week'],7)

    def test_visual_only_has_no_reuse_or_upstream_tracking(self):
        self.seed_all();before=len(self.store.rows('SELECT id FROM runs'))
        for number in TARGETS:
            self.calls.clear();self.execute(number,'visual')
            self.assertEqual([n for n,s,w in self.calls],[number])
            self.assertNotIn('reuse_history',self.controller.launcher.execute.call_args.args[1])
        self.assertEqual(len(self.store.rows('SELECT id FROM runs')),before+4)

    def test_scheduled_weekly_entrypoint_and_tracking_remain_single_run(self):
        from mini_hq import data_policy as policy
        self.store.set_setting('option1_automation_enabled',True)
        params=policy.occurrences(policy.WEEKLY,self.app,self.now)[-1]
        run_id=self.controller._submit_operation(policy.WEEKLY,params,None,'catch_up',self.now)
        run=self.store.run(run_id);parameters=json.loads(run['parameters'])
        self.controller._advance_operation(run,parameters)
        self.controller.production_jobs[run_id].result(timeout=5)
        self.controller._advance_operation(self.store.run(run_id),parameters)
        self.assertEqual(self.store.run(run_id)['state'],'SUCCESS')
        self.assertEqual([n for n,s,w in self.calls],['2001'])
        self.assertEqual(len(self.data_rows('2001')),1)
        self.assertNotIn('reuse_history',self.controller.launcher.execute.call_args.args[1])
        self.assertNotIn('visual_mode',parameters)
        self.assertIs(self.entry_calls[0][3]['include_visual_followups'],False)

    def test_scheduled_rankings_has_no_visual_followup(self):
        with redirect_stdout(io.StringIO()):
            self.assertTrue(runner.dispatch(Path(self.app['source_project']),'2003',2026,9))
        self.assertEqual(self.calls,[('2003',2026,9)])
        self.assertIs(self.entry_calls[0][3]['include_visual_followups'],False)

    def test_scheduled_intake_does_not_queue_stories_or_visuals(self):
        from mini_hq import data_policy as policy
        self.now=datetime(2026,11,8,2,tzinfo=timezone.utc)  # Saturday 21:00 EST, reporting Week 9.
        for operation in (policy.INTAKE,policy.STORIES):self.store.set_setting(policy.setting(operation),True)
        params=policy.occurrences(policy.INTAKE,self.app,self.now)[0]
        intake=self.controller._submit_operation(policy.INTAKE,params,None,'catch_up',self.now)
        def finish(run_id):
            parameters=json.loads(self.store.run(run_id)['parameters'])
            self.controller._advance_operation(self.store.run(run_id),parameters)
            self.controller.production_jobs[run_id].result(timeout=5)
            self.controller._advance_operation(self.store.run(run_id),parameters)
            self.assertEqual(self.store.run(run_id)['state'],'SUCCESS')
        finish(intake)
        self.controller.operation_scheduling_tick(self.now)
        self.assertEqual(self.data_rows('2005'),[])
        self.assertEqual(self.calls,[('2004',2026,9)])
        self.assertEqual(len(self.data_rows('2004')),1)
        self.assertTrue(all(call[3]['include_visual_followups'] is False for call in self.entry_calls))

    def test_each_selected_visual_failure_stays_failed_with_no_unrequested_visuals(self):
        for offset,number in enumerate(TARGETS):
            self.calls.clear();self.fail={number}
            run=self.execute(number,week=4+offset)
            self.assertEqual(run['state'],'FAILED')
            self.assertEqual([n for n,s,w in self.calls],list(runner.manual_visual_plan(number,'full')[1]))
            self.assertEqual([n for n,s,w in self.calls if n.startswith('300')],[number])
            result=json.loads(run['result'])
            log=Path(result['execution']['stdout_path']).read_text(encoding='utf-8')
            self.assertIn(f'[{number}] {number} fixture [FAILED]',log)
            self.assertTrue(all(self.data_rows(n)[-1]['state']=='SUCCESS' for n in runner.manual_visual_plan(number,'full')[0]))

    def test_schedules_settings_and_existing_history_are_preserved(self):
        names=('operation_schedules','schedules','background_settings')
        before={n:self.store.rows('SELECT * FROM '+n) for n in names}
        old=self.seed_success('2001',age=timedelta(days=2));old_row=self.store.run(old)
        self.execute()
        self.assertEqual(self.store.run(old),old_row)
        for n in names:self.assertEqual(self.store.rows('SELECT * FROM '+n),before[n])

    def test_direct_run_reuse_uses_data_completion_not_later_sibling_finish(self):
        run_id=self.seed_success('2001',age=timedelta(minutes=1))
        row=self.store.run(run_id);result=json.loads(row['result'])
        result['producer_steps']=[dict(number='2001',state='OK',finished_at=(NOW-timedelta(hours=12)).isoformat())]
        self.store.execute('UPDATE runs SET result=? WHERE id=?',(json.dumps(result),run_id))
        self.execute('3002')
        self.assertEqual([n for n,s,w in self.calls],['2001','2003','2004','3002'])

    def test_manual_upstream_records_do_not_create_automatic_injury_followups(self):
        from mini_hq import data_policy as policy
        self.now=datetime(2026,11,7,22,tzinfo=timezone.utc)
        self.execute(phase='SATURDAY');before=self.store.rows('SELECT * FROM runs')
        self.store.set_setting(policy.setting(policy.STORIES),True)
        self.assertTrue(policy.authorized(self.store,self.controller.operations[policy.STORIES]))
        self.controller.operation_scheduling_tick(self.now)
        # Fixed manual pipeline records are manual, so the existing automatic
        # dependency scan must not queue another 2005 for this intake.
        self.assertEqual(self.store.rows('SELECT * FROM runs'),before)

    def test_actual_manual_intake_record_remains_usable_by_existing_dependency_method(self):
        self.execute(phase='SATURDAY')
        intake=self.data_rows('2004')[0]
        selected=self.controller._dependency(intake['id'],self.now,manual=True)
        self.assertEqual((selected['season'],selected['week'],selected['phase']),(2026,8,'SATURDAY'))
        self.assertEqual(selected['occurrence'],intake['started_at'])

    def test_reporting_week_18_does_not_invent_reporting_week_19(self):
        run=self.execute('3001',week=18)
        self.assertEqual(run['state'],'SUCCESS')
        self.assertTrue(all(w==18 for n,s,w in self.calls))


class ReusePredicateTests(unittest.TestCase):
    def old(self,**fields):
        return dict(dict(number='2003',run_id=12,season=2026,week=8,phase=None,
            inputs={'generation':'a'},success=True,finished_at=(NOW-timedelta(hours=1)).isoformat()),**fields)

    def test_matching_inputs_period_phase_state_and_future_timestamp(self):
        for field,value in [('season',2025),('week',9),('phase','SATURDAY'),('success',False),
            ('inputs',{'generation':'b'}),('finished_at',None),('finished_at',(NOW+timedelta(seconds=1)).isoformat())]:
            self.assertIsNone(runner.reusable([self.old(**{field:value})],'2003',2026,8,None,{'generation':'a'},NOW))
        self.assertIsNone(runner.reusable([self.old()],'2003',2026,8,None,None,NOW))

    def test_latest_qualifying_success_and_precise_twelve_hour_cutoff(self):
        old=self.old(run_id=10,finished_at=(NOW-timedelta(hours=12)).isoformat())
        fresh=self.old(run_id=11,finished_at=(NOW-timedelta(hours=12)+timedelta(microseconds=1)).isoformat())
        self.assertIsNone(runner.reusable([old],'2003',2026,8,None,{'generation':'a'},NOW))
        self.assertEqual(runner.reusable([old,fresh],'2003',2026,8,None,{'generation':'a'},NOW)['run_id'],11)


class RefreshDialogTests(unittest.TestCase):
    def native_answer(self,answer):
        import tkinter as tk
        from tkinter import ttk
        original_tk=tk.Tk;observed=[];errors=[]
        def create_root():
            root=original_tk()
            def widgets(parent):
                for widget in parent.winfo_children():
                    yield widget;yield from widgets(widget)
            def press(attempt=0):
                dialogs=[w for w in root.winfo_children() if isinstance(w,tk.Toplevel)]
                if not dialogs or dialogs[0].grab_current()!=dialogs[0]:
                    if attempt<100:root.after(20,lambda:press(attempt+1));return
                    errors.append('Refresh modal did not become ready')
                    for dialog in dialogs:dialog.cancel()
                    return
                dialog=dialogs[0]
                try:
                    buttons=[w for w in widgets(dialog) if isinstance(w,ttk.Button)]
                    labels=[w.cget('text') for w in widgets(dialog) if isinstance(w,ttk.Label)]
                    observed.append(dict(question='\n'.join(labels),buttons=[b.cget('text') for b in buttons]))
                    expected='Yes — Run Again' if answer else 'No — Reuse Existing'
                    next(b for b in buttons if b.cget('text')==expected).invoke()
                except BaseException as error:errors.append(repr(error));dialog.cancel()
            root.after(20,press)
            return root
        old=dict(number='2001',season=2026,week=9,run_id=7,finished_at='2026-11-03T20:09:00+00:00')
        with patch('tkinter.Tk',side_effect=create_root):result=runner.refresh_again(old)
        self.assertEqual(errors,[]);self.assertIs(result,answer)
        self.assertIn('2001 — Weekly Performance successfully ran for 2026 Week 9',observed[0]['question'])
        self.assertIn('November 3 at 3:09 PM EST',observed[0]['question'])
        self.assertEqual(observed[0]['buttons'],['Yes — Run Again','No — Reuse Existing'])
        return observed[0]

    def test_native_yes_and_no_show_matching_success_period_and_eastern_time(self):
        evidence=[dict(self.native_answer(answer),answer=answer) for answer in (True,False)]
        (WORK/'refresh_dialog_evidence.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')

    def test_3002_reuses_existing_phase_control_only_for_full_pipeline(self):
        import tkinter as tk
        from tkinter import ttk
        from mini_hq.operations_ui import VisualRunChoice
        root=tk.Tk();root.withdraw()
        dialog=VisualRunChoice.__new__(VisualRunChoice);tk.Toplevel.__init__(dialog,root);dialog.number='3002'
        try:
            dialog.body(dialog)
            combo=next(w for w in dialog.winfo_children() if isinstance(w,ttk.Combobox))
            dialog.choice.set('full');dialog.phase.set('SATURDAY');dialog.apply()
            self.assertEqual(str(combo.cget('state')),'readonly')
            self.assertEqual(dialog.result,dict(choice='full',phase='SATURDAY'))
            dialog.choice.set('visual');dialog.apply()
            self.assertEqual(str(combo.cget('state')),'disabled')
            self.assertEqual(dialog.result,dict(choice='visual',phase=None))
        finally:dialog.destroy();root.update_idletasks();root.destroy()


class ProducerPersistenceTests(unittest.TestCase):
    def test_fresh_session_visual_reloads_existing_producer_choices(self):
        namespace=dict(ROOT=Path('unused'),datetime=datetime,timezone=timezone)
        extracted(WORK/'fixtures/producer_on_demand.py',{'OnDemandSession'},namespace)
        cls=namespace['OnDemandSession'];session=object.__new__(cls)
        session.fixture=False;session.root=Path('unused');session.clock=lambda:NOW;session.choices=[]
        bundle=SimpleNamespace(input_sha256='fixture-input');session.bundles={'ALL':bundle,'AFC_WEST':bundle}
        session.freeze=Mock();session._saved_choices=Mock(return_value=[{'identity':'saved','variant':1}])
        build=Mock(return_value=dict(folder='unused',build_sha256='fixture'))
        namespace.update(build_on_demand=build,publish_review=Mock(return_value=('fixture-output',)))
        with redirect_stdout(io.StringIO()):session.action('5')
        session._saved_choices.assert_called_once_with(bundle)
        self.assertEqual(build.call_args.kwargs['enrichment_choices'],[{'identity':'saved','variant':1}])


class EvidenceWireTests(BoardFixture):
    def test_adapter_passes_full_history_and_reads_step_evidence_without_spawning(self):
        interpreter=self.directory/'fixture.exe';interpreter.write_bytes(b'fixture')
        adapter=OperationAdapter(dict(self.app,source_interpreter=str(interpreter)),self.directory/'state')
        history=[dict(number='2001',run_id=5)]
        step=dict(number='2001',state='OK',inputs={'generation':'a'})
        raw=(runner.EVIDENCE_PREFIX+json.dumps(dict(steps=[step],reused=[]))+'\n').encode()
        commands=[]
        def spawn(command,**options):
            commands.append((command,options))
            return SimpleNamespace(pid=10,stdout=io.BytesIO(raw),stderr=io.BytesIO(b''),wait=lambda:0)
        with patch('mini_hq.subprocess_adapter.subprocess.Popen',side_effect=spawn):
            result=adapter.execute('3001',dict(season=2026,week=8,manual_run=True,visual_mode='full',reuse_history=history),100)
            self.assertEqual(result['producer_steps'],[step])
            command,options=commands[-1]
            self.assertEqual(json.loads(command[command.index('--reuse-history')+1]),history)
            self.assertEqual(options['stdin'],-3)  # existing subprocess.DEVNULL
            adapter.execute('3001',dict(season=2026,week=8,manual_run=True,visual_mode='visual'),101)
            self.assertNotIn('--reuse-history',commands[-1][0])
            result=adapter.execute('2001',dict(season=2026,week=9,occurrence='fixture-slot'),102)
            self.assertNotIn('--reuse-history',commands[-1][0])
            self.assertEqual(result['producer_inputs'],{'generation':'a'})

    def test_generation_and_source_identity_capture_uses_existing_producer_inputs(self):
        project=Path(self.app['source_project'])
        rankings=project/'weekly_consensus_rankings/data/2026/week_08'
        rankings.mkdir(parents=True)
        for name in ('refresh_report.json','a.csv','b.csv','consensus_rankings.csv'):
            (rankings/name).write_text('fixture',encoding='utf-8')
        intake=project/'weekly_injury_reports/data/2026/week_08/intake/current.json'
        intake.parent.mkdir(parents=True);intake.write_text('{"run_id":"one","sha256":"fixture"}',encoding='utf-8')
        weekly=SimpleNamespace(read_pointer=lambda *a:({'weeks':{'7':{'generation':'weekly-prior'},'8':{'generation':'weekly-one'}}},None))
        session=SimpleNamespace(freeze=Mock(),bundles={'ALL':object()},_enrichment_context=Mock(return_value={'inputs_sha256':'stable'}))
        with patch.dict(sys.modules,{'weekly_performance.publication':weekly,
                'weekly_consensus_rankings.weekly_consensus':SimpleNamespace(SOURCES={'a':'a.csv','b':'b.csv'})}):
            old=REAL_REFERENCES(project,'2005',2026,8,session)
            self.assertEqual(old['on_demand'],{'inputs_sha256':'stable'})
            intake.write_text('{"run_id":"two","sha256":"fixture"}',encoding='utf-8')
            self.assertNotEqual(old,REAL_REFERENCES(project,'2005',2026,8,session))
            before=REAL_REFERENCES(project,'2003',2026,8)
            (rankings/'a.csv').write_text('changed',encoding='utf-8')
            self.assertNotEqual(before,REAL_REFERENCES(project,'2003',2026,8))
            self.assertEqual(REAL_REFERENCES(project,'2001',2026,9),{'generation':'weekly-one'})
            self.assertEqual(REAL_REFERENCES(project,'2005',2026,8)['weekly'],{'generation':'weekly-prior'})
            (rankings/'a.csv').unlink()
            self.assertIsNone(REAL_REFERENCES(project,'2005',2026,8))
