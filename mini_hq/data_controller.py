"""One production scheduling/admission/execution lane on the existing controller."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from uuid import uuid4
from . import data_policy as policy
from .department_catalog import display_number
from .periods import EASTERN, resolve


class DataAutomationMixin:
    def _now(self):
        return self.clock() if hasattr(self,'clock') else datetime.now(timezone.utc)

    def data_automation_status(self, identifier):
        if identifier not in policy.SUPPORTED:
            raise ValueError('Unsupported operation')
        return dict(operation_id=identifier,enabled=policy.authorized(self.store,self.operations[identifier]),
            persisted_enabled=self.store.setting(policy.setting(identifier),False),
            paused=self.paused,policy=policy.POLICIES[identifier])

    def set_data_automation(self, identifier, enabled, approval_reference=None):
        if identifier not in policy.SUPPORTED or type(enabled) is not bool:
            raise ValueError('Known operation and boolean required')
        if enabled and self.operations[identifier].get('production_enabled') is not True:
            raise PermissionError('Operation has no enabled execution interface')
        with self.dispatch_lock:
            self.store.set_setting(policy.setting(identifier),enabled)
            self.store.event(dict(workflow=identifier,mode='schedule'),
                'Operation scheduling '+('enabled' if enabled else 'disabled'))
        self.wake.set()
        return self.data_automation_status(identifier)

    def set_weekly_automation(self, enabled):
        self.set_data_automation(policy.WEEKLY,enabled)
        return self.weekly_automation_status()

    def weekly_automation_status(self):
        from .periods import next_tuesday
        return dict(self.data_automation_status(policy.WEEKLY),catch_up=True,
            next_eligibility=next_tuesday(self._now()).isoformat())

    def _dependency(self, parent_id, now, manual=False):
        parent=self.store.run(parent_id)
        params=json.loads(parent['parameters']);result=json.loads(parent.get('result') or '{}')
        succeeded=(result.get('launcher')=='subprocess' and result.get('exit_code')==0
                   and result.get('execution_state')=='completed') or (
                   parent['verification_state']=='verified' and result.get('execution_verified') is True) or (
                   result.get('launcher')=='subprocess' and result.get('producer_step_state')=='OK'
                   and result.get('execution_state')=='completed')
        if parent['operation_id']!=policy.INTAKE or parent['mode']!='real' or parent['state']!='SUCCESS' or not succeeded:
            raise ValueError('Successful real 2004 required')
        ended=datetime.fromisoformat((result.get('execution') or {}).get('finished_at') or parent['ended_at'])
        if not timedelta(0)<=now-ended<=timedelta(hours=6):
            raise ValueError('Intake completion outside dependency window')
        phase=params.get('phase')
        local=now.astimezone(EASTERN)
        if not manual and (phase,local.weekday()) not in {('WEDNESDAY',2),('SATURDAY',5)}:
            raise ValueError('Intake phase is no longer current')
        rows=self.store.rows("SELECT * FROM runs WHERE operation_id=? AND mode='real' ORDER BY id DESC",(policy.INTAKE,))
        same=[r for r in rows if all(json.loads(r['parameters']).get(k)==params.get(k) for k in ('season','week','phase'))]
        if not same or same[0]['id']!=parent_id:
            raise ValueError('Newer intake supersedes dependency')
        deadline=ended+timedelta(hours=6)
        if not manual:
            deadline=min(deadline,datetime.combine(local.date()+timedelta(days=1),datetime.min.time(),EASTERN))
        return dict(season=params['season'],week=params['week'],phase=phase,
            occurrence=params['occurrence'],deadline=deadline.isoformat())

    def _statistics_dependency(self, parent_id):
        # Process metadata only. FFP authenticates the transported source pin.
        parent=self.store.run(parent_id)
        params=json.loads(parent['parameters']);result=json.loads(parent.get('result') or '{}')
        if (parent['operation_id']!=policy.WEEKLY or parent['mode']!='real' or parent['state']!='SUCCESS'
                or result.get('launcher')!='subprocess' or result.get('execution_state')!='completed'
                or not (result.get('exit_code')==0 or result.get('producer_step_state')=='OK')
                or not result.get('producer_inputs')):
            raise ValueError('Successful real 2001 with producer source reference required')
        return dict(season=params['season'],week=params['week'],phase=None,
                    occurrence=parent['ended_at'],statistics_mode='data',
                    statistics_dependency=result['producer_inputs'])

    def _statistics_catch_up(self, now):
        if not policy.authorized(self.store,self.operations[policy.STATISTICS]):return
        # Latest successful request per season; football eligibility remains in FFP.
        seen=set()
        parents=self.store.rows("SELECT * FROM runs WHERE operation_id=? AND mode='real' AND state='SUCCESS' ORDER BY json_extract(parameters,'$.week') DESC,id DESC",(policy.WEEKLY,))
        for parent in parents:
            season=json.loads(parent['parameters'])['season']
            if season in seen:continue
            try:params=self._statistics_dependency(parent['id'])
            except ValueError:continue
            seen.add(season)
            self._submit_operation(policy.STATISTICS,params,parent['id'],'dependency',now)

    def _visual_overlap(self, numbers, *, visual_request=False):
        from .operation_runner import manual_visual_plan, execution_numbers
        from .department_catalog import manual_visual_operation
        for run in self.store.rows("SELECT * FROM runs WHERE mode='real' AND state IN ('QUEUED','RUNNING','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED')"):
            params=json.loads(run['parameters'])
            if params.get('visual_mode'):
                op=manual_visual_operation(self.operations.values(),run['operation_id'])
                old=manual_visual_plan(display_number(op) if op['option'] is not None else '3002',params['visual_mode'])[1]
            elif visual_request:
                old=execution_numbers(display_number(self.operations.get(run['operation_id'])))
            else:continue
            if set(numbers).intersection(old):
                raise ValueError('An overlapping operation is already queued or running (run #'+str(run['id'])+')')

    def submit_visual(self, identifier, choice, parameters):
        """One manual request, one existing producer child, one existing run record."""
        from .department_catalog import manual_visual_operation
        from .operation_runner import manual_visual_plan, MANUAL_INJURY_PHASES
        from .config import validate_period
        operation=manual_visual_operation(self.operations.values(),identifier)
        number=display_number(operation) if operation['option'] is not None else '3002'
        selections,plan=manual_visual_plan(number,choice)
        parameters=validate_period(parameters)
        with self.dispatch_lock:
            if not self.accepting or self.draining or parameters.get('production_confirmed') is not True:
                raise PermissionError('Explicit manual confirmation required; controller must be accepting')
            if not self.workflows[operation['department']]['manual_enabled']:
                raise PermissionError('Workflow is disabled')
            if choice=='full' and not (number=='3004' and parameters.get('phase')=='ON_DEMAND'):
                upstream={display_number(op):op for op in self.operations.values()}
                if any(upstream[n].get('production_enabled') is not True or not self.workflows[upstream[n]['department']]['manual_enabled'] for n in selections):
                    raise PermissionError('A selected upstream operation is disabled')
            injury=number in ('3003','3004') or (choice=='full' and '2004' in selections)
            if injury and parameters.get('phase') not in MANUAL_INJURY_PHASES:
                raise ValueError('Select Wednesday, Saturday, or On-Demand')
            phase=parameters.get('phase') if injury else None
            params=dict(season=parameters['season'],week=parameters['week'],phase=phase,
                        occurrence=self._now().isoformat(),launcher='subprocess',manual_run=True,
                        visual_mode=choice,visual_number=number,execution_plan=list(plan))
            active=self.store.rows("SELECT * FROM runs WHERE operation_id=? AND mode='real' AND state IN ('QUEUED','RUNNING')",(identifier,))
            if active:
                old=json.loads(active[0]['parameters'])
                if all(old.get(k)==params.get(k) for k in ('season','week','phase','visual_mode')):return active[0]['id']
                raise ValueError('Visual already has an active request with different choices')
            self._visual_overlap(plan,visual_request=True)
            params['resolved_period']=resolve(operation,params)
            if injury:params['use_ollama']=self.store.setting('data_stories_use_ollama',False) is True
            return self.store.enqueue_operation(operation,params,'manual:'+uuid4().hex,'manual')

    def _submit_operation(self, identifier, parameters, parent_id, trigger, now=None):
        now=now or self._now()
        with self.dispatch_lock:
            manual=trigger=='manual'
            if not self.accepting or self.draining or (self.paused and not manual):
                raise PermissionError('Operation admission paused or draining')
            operation=self.operations.get(identifier)
            if not operation or (not manual and not policy.authorized(self.store,operation)):
                raise PermissionError('Operation scheduling is disabled')
            if manual and (identifier not in (*policy.SUPPORTED,'refresh_player_usage','refresh_defense_vs_position')
                    or operation.get('production_enabled') is not True or parameters.get('production_confirmed') is not True):
                raise PermissionError('Explicit Run Now confirmation required for a supported operation')
            if not self.workflows[operation['department']]['manual_enabled']:
                raise PermissionError('Workflow is disabled')
            if parameters.get('request_id')=='e85dc9226c61485ea7e8b77a2ad8b4dd':
                raise ValueError('Run #12 is historical and cannot be replayed')
            if parameters.get('execution_context') or parameters.get('manual_acceptance'):
                raise ValueError('Retained producer execution contexts cannot be replayed')
            if identifier in policy.STATISTICS_GROUP:
                active=self.store.rows("SELECT id FROM runs WHERE operation_id IN (?,?) AND mode='real' AND state IN ('QUEUED','RUNNING','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED')",policy.STATISTICS_GROUP)
                if active:
                    if manual:raise ValueError('Shared 2006/2007 refresh is already queued or running')
                    return active[0]['id']
            if manual:
                if identifier in ('refresh_player_usage','refresh_defense_vs_position'):
                    mode=parameters.get('statistics_mode','data')
                    if mode not in ('data','full'):raise ValueError('Invalid statistics mode')
                    active=self.store.rows("SELECT id FROM runs WHERE operation_id IN ('refresh_player_usage','refresh_defense_vs_position') AND mode='real' AND state IN ('QUEUED','RUNNING','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED')")
                    if active:raise ValueError('Shared 2006/2007 refresh is already queued or running')
                expected=dict(season=parameters['season'],week=parameters['week'],occurrence=now.isoformat())
                if identifier in ('refresh_player_usage','refresh_defense_vs_position'):expected['statistics_mode']=parameters.get('statistics_mode','data')
                if identifier in (policy.INTAKE,policy.STORIES):
                    if parameters.get('phase') not in ('WEDNESDAY','SATURDAY'):
                        raise ValueError('Select the intended open Injury phase explicitly; the producer will enforce it')
                    expected['phase']=parameters['phase']
                if identifier==policy.STORIES:
                    if parent_id is None:
                        parents=self.store.rows("""SELECT id FROM runs WHERE operation_id=? AND mode='real'
                            AND json_extract(parameters,'$.season')=? AND json_extract(parameters,'$.week')=?
                            AND json_extract(parameters,'$.phase')=? ORDER BY id DESC LIMIT 1""",
                            (policy.INTAKE,parameters['season'],parameters['week'],parameters['phase']))
                        if not parents:raise ValueError('Run matching 2004 successfully before 2005')
                        parent_id=parents[0]['id']
                    expected=self._dependency(parent_id,now,manual=True)
                active=self.store.rows("SELECT id,parameters FROM runs WHERE operation_id=? AND mode='real' AND state IN ('QUEUED','RUNNING')",(identifier,))
                if active:
                    previous=json.loads(active[0]['parameters'])
                    if any(previous.get(k)!=expected.get(k) for k in ('season','week','phase')):
                        raise ValueError('Operation already has an active run for another period/phase')
                    return active[0]['id']
            elif identifier in policy.STATISTICS_GROUP:
                if identifier!=policy.STATISTICS or trigger!='dependency' or type(parent_id) is not int:
                    raise ValueError('Use one coordinated after-2001 dependency, never a clock schedule')
                expected=self._statistics_dependency(parent_id)
            elif identifier==policy.STORIES:
                if trigger!='dependency' or type(parent_id) is not int:
                    raise ValueError('Stories require a successful matching 2004 dependency')
                expected=self._dependency(parent_id,now)
            else:
                candidates=policy.occurrences(identifier,self.app,now)
                expected=next((p for p in candidates if all(parameters.get(k)==p.get(k)
                    for k in ('season','week','phase','occurrence'))),None)
                if expected is None:
                    raise ValueError('Not an eligible scheduled occurrence')
            if any(parameters.get(k)!=expected.get(k) for k in ('season','week','phase')):
                raise ValueError('Operation period/phase mismatch')
            if trigger!='manual' and identifier not in policy.STATISTICS_GROUP:
                old=policy.legacy_consumed(self.store,identifier,expected)
                if old is not None:
                    return old
            from .operation_runner import execution_numbers
            try:self._visual_overlap(execution_numbers(display_number(operation)))
            except ValueError:
                if not manual:return None  # Same unconsumed retry behavior as an active operation slot.
                raise
            params=dict(expected,launcher='subprocess',resolved_period=resolve(operation,expected))
            if manual:params['manual_run']=True
            if identifier==policy.STORIES:
                params['use_ollama']=self.store.setting('data_stories_use_ollama',False) is True
            slot='manual:'+uuid4().hex if trigger=='manual' else policy.slot_key(params)
            if not manual and identifier in policy.STATISTICS_GROUP:
                import hashlib
                key=hashlib.sha256(json.dumps(params['statistics_dependency'],sort_keys=True).encode()).hexdigest()
                previous=[r for r in self.store.rows("SELECT * FROM runs WHERE operation_id=? AND mode='real' ORDER BY id DESC",(identifier,))
                          if json.loads(r['parameters']).get('statistics_dependency')==params['statistics_dependency']
                          and json.loads(r['parameters']).get('season')==params['season']
                          and json.loads(r['parameters']).get('week')==params['week']]
                if previous:
                    old=previous[0]
                    if old['state']=='SUCCESS':return old['id']
                    if not old.get('ended_at') or now-datetime.fromisoformat(old['ended_at'])<timedelta(minutes=15):return None
                slot='statistics:'+str(params['season'])+':'+str(params['week'])+':'+key+':'+str(len(previous))
            try:
                return self.store.enqueue_operation(operation,params,slot,trigger,parent_id)
            except sqlite3.IntegrityError:
                # A different occurrence is pending; leave this one unconsumed.
                return None

    def operation_scheduling_tick(self, now):
        if self.paused or self.draining:
            return
        try:self._statistics_catch_up(now)
        except Exception as exc:self.store.problem('Scheduling shared statistics: '+str(exc))
        for identifier in (policy.WEEKLY,policy.PROFILES,policy.RANKINGS,policy.INTAKE):
            if not policy.authorized(self.store,self.operations[identifier]):
                continue
            try:
                for params in policy.occurrences(identifier,self.app,now):
                    self._submit_operation(identifier,params,None,'catch_up',now)
            except Exception as exc:
                self.store.problem('Scheduling '+identifier+': '+str(exc))

    def _advance_operation(self, run, parameters):
        now=self._now();identifier=run['operation_id']
        if parameters.get('launcher')!='subprocess':
            raise PermissionError('Legacy pending execution requires reviewed cutover')
        if run['state']=='QUEUED':
            manual=run['trigger']=='manual'
            visual=manual and parameters.get('visual_mode') in ('full','visual')
            if visual:
                from .department_catalog import manual_visual_operation
                from .operation_runner import manual_visual_plan
                target=manual_visual_operation(self.operations.values(),identifier)
                if display_number(target)!=parameters.get('visual_number'):raise ValueError('Visual request identity mismatch')
                manual_visual_plan(parameters['visual_number'],parameters['visual_mode'])
            enabled=visual or (self.operations[identifier].get('production_enabled') is True if manual else policy.authorized(self.store,self.operations[identifier]))
            if not enabled or (self.paused and not manual) or self.draining:
                return
            if parameters.get('deadline') and now>datetime.fromisoformat(parameters['deadline']):
                self.store.transition(run['id'],'DISABLED','Scheduled occurrence expired before launch',
                    result=dict(launcher='subprocess',execution_state='expired'))
                return
            if not manual and identifier in policy.STATISTICS_GROUP:
                if self._statistics_dependency(run['parent_id'])['statistics_dependency']!=parameters['statistics_dependency']:
                    raise ValueError('Parent source reference changed')
            if identifier==policy.STORIES:
                self._dependency(run['parent_id'],now,manual=manual)
            if self.launcher.busy():
                return
            self.store.transition(run['id'],'RUNNING','Starting producer operation',progress_kind='unknown')
        if run['id'] not in self.production_jobs:
            if self.executor is None:
                self.executor=ThreadPoolExecutor(max_workers=2,thread_name_prefix='hq-worker')
            def progress(message,data):
                if 'producer_step' not in data:
                    self.store.execute('UPDATE runs SET started_at=? WHERE id=?',(data['started_at'],run['id']))
                self.store.event(self.store.run(run['id']),message,data=data)
            launch_parameters=parameters
            if parameters.get('visual_mode')=='full' and not (parameters.get('visual_number')=='3004' and parameters.get('phase')=='ON_DEMAND'):
                launch_parameters=dict(parameters,reuse_history=self._manual_reuse_history(parameters))
            self.production_jobs[run['id']]=self.executor.submit(self.launcher.execute,
                parameters['visual_number'] if parameters.get('visual_mode') else display_number(self.operations[identifier]),launch_parameters,run['id'],progress)
            return
        future=self.production_jobs[run['id']]
        if not future.done():
            return
        del self.production_jobs[run['id']]
        try:
            result=future.result()
        except Exception as exc:
            result=dict(launcher='subprocess',exit_code=None,execution_state='failed',
                        execution_verified=False,error=str(exc))
            self.store.execute('UPDATE runs SET started_at=NULL WHERE id=?',(run['id'],))
        if result['execution_state']=='writer_busy':
            self.store.transition(run['id'],'QUEUED','Waiting for producer writer',result=result)
            self.store.execute('UPDATE runs SET started_at=NULL WHERE id=?',(run['id'],))
            return
        success=result['execution_state']=='completed' and result['exit_code']==0
        statistics=identifier in ('refresh_player_usage','refresh_defense_vs_position')
        if statistics:success=success and result.get('execution_verified') is True
        if parameters.get('visual_mode')=='full' and not (parameters.get('visual_number')=='3004' and parameters.get('phase')=='ON_DEMAND'):
            self._record_manual_upstream(run,result)
        self.store.execute('UPDATE runs SET verification_state=? WHERE id=?',('verified' if statistics and success else 'process_exit',run['id']))
        self.store.transition(run['id'],'SUCCESS' if success else 'FAILED',
            'Completed (exit 0)' if success else 'Producer operation failed',
            result=result,error=result.get('error'),progress=100 if success else None)

    def _manual_reuse_history(self, parameters):
        """Existing matching attempts, including failed latest intake supersession."""
        from .monitoring import completed_execution
        target=parameters['week']
        numbers={op['id']:display_number(op) for op in self.operations.values()
                 if display_number(op) in ('2001','2003','2004','2005')}
        history=[]
        latest_intake_seen=False
        for run in self.store.rows("SELECT * FROM runs WHERE mode='real' ORDER BY id DESC"):
            number=numbers.get(run['operation_id'])
            if not number: continue
            params=json.loads(run['parameters']);result=json.loads(run.get('result') or '{}')
            phase=parameters.get('phase') if number in ('2004','2005') else None
            week=target
            if (params.get('season'),params.get('week'),params.get('phase'))!=(parameters['season'],week,phase): continue
            latest_intake=number=='2004' and not latest_intake_seen
            if number=='2004':latest_intake_seen=True
            own=next((step for step in result.get('producer_steps',[]) if step['number']==number and step['state']=='OK'),{})
            finished=own.get('finished_at') or (result.get('execution') or {}).get('finished_at') or run.get('ended_at')
            try:recent=timedelta(0)<=self._now()-datetime.fromisoformat(finished)<timedelta(hours=12)
            except (TypeError,ValueError):recent=False
            if not latest_intake and not (recent and completed_execution(run) and result.get('producer_inputs')): continue
            history.append(dict(number=number,run_id=run['id'],season=params['season'],week=week,phase=phase,
                finished_at=finished,
                success=completed_execution(run),inputs=result.get('producer_inputs')))
        return history

    def _record_manual_upstream(self, parent, result):
        """One existing history row per observed data invocation; never for reuse."""
        operations={display_number(op):op for op in self.operations.values()}
        for step in result.get('producer_steps',[]):
            if step['number'] not in ('2001','2003','2004','2005'): continue
            params=dict(season=step['season'],week=step['week'],phase=step.get('phase'),
                        occurrence=step['started_at'],launcher='subprocess',manual_run=True,
                        manual_pipeline_run_id=parent['id'])
            params['resolved_period']=resolve(operations[step['number']],params)
            run_id=self.store.enqueue_operation(operations[step['number']],params,
                f'manual-pipeline:{parent["id"]}:{step["number"]}','manual')
            if self.store.run(run_id)['state']!='QUEUED': continue
            execution=dict(result['execution'],started_at=step['started_at'],
                           finished_at=step.get('finished_at') or result['execution']['finished_at'])
            execution['elapsed_seconds']=(datetime.fromisoformat(execution['finished_at'])-
                                          datetime.fromisoformat(execution['started_at'])).total_seconds()
            # The producer step supplies its outcome; no individual OS exit code exists.
            evidence=dict(launcher='subprocess',execution=execution,exit_code=None,
                process_exit_code=result['exit_code'],producer_step_state=step['state'],
                timing_source='Existing producer stdout markers observed in child',
                producer_inputs=step.get('inputs'),execution_verified=False,
                execution_state='completed' if step['state']=='OK' else 'failed')
            self.store.execute("UPDATE runs SET started_at=?,verification_state='producer_step' WHERE id=?",
                               (step['started_at'],run_id))
            self.store.transition(run_id,'SUCCESS' if step['state']=='OK' else 'FAILED',
                'Producer step completed' if step['state']=='OK' else 'Producer step failed or interrupted',result=evidence)
            self.store.execute('UPDATE runs SET ended_at=? WHERE id=?',(execution['finished_at'],run_id))
