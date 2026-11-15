"""Event-driven jobs on a background thread, independent of Tk rendering."""
import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
from .adapters import InspectionAdapter, ProductionAdapter
from .subprocess_adapter import OperationAdapter
from .config import validate_period, load_operations
from .store import ACTIVE, utcnow
from .department_catalog import reject_pending
from .data_controller import DataAutomationMixin
from . import data_policy


class Controller(DataAutomationMixin):
    def __init__(self, store, app, workflows, demo_step_seconds=1.4, operations=None, preserve_pending=False):
        self.store, self.app = store, app
        self.workflows = {w['id']: w for w in workflows}
        self.operations = {op['id']:op for op in (operations if operations is not None else load_operations())}
        self.inspector = InspectionAdapter(app)
        self.production = ProductionAdapter(app, workflows)
        self.launcher = OperationAdapter(app, store.directory)
        self.manual_acceptance = None  # Only the lock-owning BackgroundHost attaches it.
        self.production_jobs = {}
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.step_seconds = demo_step_seconds
        self.next_step = {}
        self.accepting=True
        self.draining=False
        self.paused=store.setting('scheduling_paused',False)
        self.dispatch_lock=threading.RLock()
        self.executor=None
        self.inspections={}
        self.store.recover(preserve_pending)

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        if self.executor is None:
            self.executor=ThreadPoolExecutor(max_workers=2,thread_name_prefix='hq-worker')
        self.thread = threading.Thread(target=self._loop, name='mini-hq-controller', daemon=True)
        self.thread.start()

    def submit(self, workflow, mode, parameters, parent_id=None, trigger='manual', *, _acceptance=None):
        reject_pending(workflow)
        if not self.accepting:
            raise PermissionError('Mini HQ is draining; new requests are closed')
        if trigger not in ('manual','scheduled','dependency','catch_up'):
            raise ValueError('Invalid request trigger')
        operation = self.operations.get(workflow)
        target = workflow
        if operation:
            workflow = operation['department']
            if operation['option'] not in (3,4,5,6):
                parameters={key:value for key,value in parameters.items() if key!='phase'}
        if workflow not in self.workflows or mode not in ('demo', 'read_only', 'real'):
            raise ValueError('Unknown workflow or mode')
        parameters = validate_period(parameters)
        if mode!='real':
            from .periods import resolve
            parameters=dict(parameters,resolved_period=resolve(operation or dict(period_semantics='reporting'),parameters))
        if mode == 'real':
            return self._submit_operation(target, parameters, parent_id, trigger)
        if not self.workflows[workflow]['manual_enabled']:
            raise PermissionError('Workflow is disabled')
        with self.store.lock:
            if not self.accepting:
                raise PermissionError('Mini HQ is draining; new requests are closed')
            clause, identifier = ('operation_id=?',target) if operation else ('workflow=? AND operation_id IS NULL',workflow)
            existing = self.store.rows(f'SELECT id,parameters FROM runs WHERE {clause} AND mode=? AND state IN (?,?,?,?)',
                                       (identifier, mode, *ACTIVE))
            if existing:
                old = json.loads(existing[0]['parameters'])
                comparable = lambda p: {k:v for k,v in p.items() if k!='resolved_period'}
                keys = ('season','week','phase')
                different = any(old.get(k)!=parameters.get(k) for k in keys) if mode=='real' else comparable(old) != comparable(parameters)
                if different:
                    raise ValueError('This workflow already has an active job with different parameters')
                return existing[0]['id']
            now = utcnow()
            try:
                run_id = self.store.execute('INSERT INTO runs(workflow,mode,state,parameters,created_at,updated_at,message,parent_id,operation_id,progress_kind) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?)', (workflow, mode, 'QUEUED', json.dumps(parameters), now, now,
                        f"Production Option {operation['option']} queued" if mode=='real' else 'DEMO queued' if mode == 'demo' else 'Read-only inspection queued', parent_id,
                        operation['id'] if operation else None,'simulated' if mode=='demo' else 'unknown'))
            except sqlite3.IntegrityError:
                raise ValueError('Workflow is already active')
            log = str(self.store.directory/'logs'/f'run_{run_id:06d}.jsonl')
            self.store.execute('UPDATE runs SET log_path=?,trigger=?,queued_at=? WHERE id=?', (log, trigger,now, run_id))
            self.store.event(self.store.run(run_id), f"Production Option {operation['option']} queued" if mode=='real' else 'DEMO queued' if mode == 'demo' else 'Read-only inspection queued')
            # Registered dependencies are demonstrated without invoking production collectors.
            definition = operation or self.workflows[workflow]
            dependencies = [d for d in definition['dependencies'] if d.get('operation') or d.get('workflow')
                            if not d.get('when') or parameters.get(d['when'])] if mode == 'demo' else []
            for dependency in dependencies:
                child_target = dependency.get('operation') or dependency['workflow']
                child_definition = self.operations.get(child_target) or self.workflows[child_target]
                child_parameters = {k: parameters[k] for k in child_definition['required_parameters']}
                if parameters.get('phase'):
                    child_parameters['phase'] = parameters['phase']
                child_parameters['outcome'] = parameters.get('dependency_outcome', 'success')
                try:
                    child = self.submit(child_target, mode, child_parameters, parent_id=run_id,trigger='dependency')
                except Exception as exc:
                    self.store.transition(run_id, 'FAILED', 'DEMO prerequisite request blocked', error=str(exc))
                    raise
                self.store.execute('UPDATE runs SET dependency_id=? WHERE id=?', (child, run_id))
                self.store.execute('INSERT INTO run_dependencies VALUES(?,?,?)', (run_id,child,dependency['requires']))
                self.store.transition(run_id, 'WAITING_FOR_DEPENDENCY', f"DEMO waiting for {child_target} job #{child}")
            self.wake.set()
            return run_id

    def approve(self, run_id, approved=True):
        with self.store.lock:
            run = self.store.run(run_id)
            if run['mode'] != 'demo' or run['state'] != 'APPROVAL_REQUIRED':
                raise PermissionError('Only a pending demonstration can be approved here')
            self.store.transition(run_id, 'SUCCESS' if approved else 'FAILED',
                                  'DEMO approval granted; simulation complete' if approved else 'DEMO approval rejected',
                                  progress=100, approval='approved' if approved else 'rejected',
                                  error=None if approved else 'Demo approval rejected')
            if approved:
                self.store.execute("UPDATE runs SET verification_state='simulated' WHERE id=?",(run_id,))

    def tick(self):
        with self.dispatch_lock:
            self._dispatch_tick()

    def _dispatch_tick(self):
        for run in self.store.rows("SELECT * FROM runs WHERE state IN (?,?,?) ORDER BY CASE WHEN operation_id='refresh_weekly_data' AND mode='real' THEN 0 ELSE 1 END,id",
                                   ('QUEUED', 'RUNNING', 'WAITING_FOR_DEPENDENCY')):
            if self.stop_event.is_set():
                return
            try:
                if run['state']=='QUEUED' and (self.draining or not self._capacity(run)):
                    continue
                self._advance(run)
            except Exception as exc:
                result = dict(inspection_complete=False, verified=False, execution=exc.execution) if hasattr(exc,'execution') else None
                self.store.transition(run['id'], 'FAILED', f"{run['mode']}: {exc}", error=str(exc), result=result)
    def _capacity(self,run):
        active=self.store.rows("SELECT * FROM runs WHERE state='RUNNING'")
        if len(active)>=2:
            return False
        # A single HQ producer lane; inspection/demo capacity stays unchanged.
        return run['mode'] != 'real' or not any(r['mode']=='real' for r in active)

    def pause_scheduling(self,paused):
        self.paused=bool(paused)
        self.store.set_setting('scheduling_paused',self.paused)



    def begin_drain(self):
        with self.dispatch_lock,self.store.lock:
            self.accepting=False
            self.draining=True
            if self.manual_acceptance:self.manual_acceptance.close('Owner draining; no new acceptance admission')
        self.wake.set()

    def drained(self):
        return not self.store.rows("SELECT 1 FROM runs WHERE state='RUNNING'") and not self.inspections and not self.production_jobs

    def _advance(self, run):
        parameters = validate_period(json.loads(run['parameters']))
        if run['mode']=='real':
            self._advance_operation(run, parameters)
            return
        if run['mode'] not in ('demo','read_only'):
            raise PermissionError('Production execution remains disabled at dispatch')
        if run['workflow'] not in self.workflows or not self.workflows[run['workflow']]['manual_enabled']:
            raise PermissionError('Operation is no longer enabled')
        if run.get('operation_id') and run['operation_id'] not in self.operations:
            raise ValueError('Operation is no longer registered')
        if parameters.get('phase') not in (None,'WEDNESDAY','SATURDAY'):
            raise ValueError('Invalid injury report phase')
        if run['state'] == 'WAITING_FOR_DEPENDENCY':
            links = self.store.rows('SELECT dependency_id FROM run_dependencies WHERE run_id=?', (run['id'],))
            children = [self.store.run(link['dependency_id']) for link in links] or [self.store.run(run['dependency_id'])]
            failed = next((child for child in children if child['state'] in ('FAILED','DISABLED')), None)
            if failed:
                self.store.transition(run['id'], 'FAILED', 'DEMO prerequisite failed', error=f"Dependency #{failed['id']} failed")
            elif all(child['state'] == 'SUCCESS' and child['mode']=='demo' and child['verification_state']=='simulated' for child in children):
                self.store.execute('UPDATE runs SET input_references=? WHERE id=?',
                    (json.dumps([{'run_id':child['id'],'verification':'simulated'} for child in children]),run['id']))
                self.store.transition(run['id'], 'QUEUED', 'DEMO prerequisite complete; queued for simulation')
            elif all(child['state']=='SUCCESS' for child in children):
                self.store.transition(run['id'],'FAILED','Prerequisite lacks matching validation',error='Unvalidated dependency output')
            return
        if run['state'] == 'QUEUED':
            self.store.transition(run['id'], 'RUNNING', 'DEMO simulation started' if run['mode'] == 'demo' else 'Authenticating saved outputs (read-only)',
                                  progress=0 if run.get('operation_id') or run['mode']=='read_only' else 5,
                                  progress_kind='simulated' if run['mode']=='demo' else 'unknown',
                                  completed_units=0 if run.get('operation_id') and run['mode']=='demo' else None,
                                  total_units=4 if run.get('operation_id') and run['mode']=='demo' else None)
            self.next_step[run['id']] = time.monotonic() + self.step_seconds
            return
        if run['mode'] == 'read_only':
            if self.executor:
                if run['id'] not in self.inspections:
                    # Each worker owns its subprocess handle; shutdown never
                    # cancels a different worker's inspection by accident.
                    adapter=InspectionAdapter(self.app)
                    self.inspections[run['id']]=self.executor.submit(adapter.inspect,
                        run.get('operation_id') or run['workflow'],parameters,self.stop_event)
                    return
                future=self.inspections[run['id']]
                if not future.done():
                    return
                del self.inspections[run['id']]
                result=future.result()
            else:
                result = self.inspector.inspect(run.get('operation_id') or run['workflow'], parameters, self.stop_event)
            self.store.save_inspection(run,result)
            self.store.execute('UPDATE runs SET verification_state=? WHERE id=?',
                ('authenticated_saved_output' if result.get('verified') else 'inspection_only',run['id']))
            self.store.transition(run['id'], 'SUCCESS', 'Inspection complete: ' + result['summary'], progress=100, result=result,
                                  progress_kind='measured',completed_units=1,total_units=1)
            return
        if time.monotonic() < self.next_step.get(run['id'], 0):
            return
        operation = self.operations.get(run.get('operation_id'))
        units = min(4,(run.get('completed_units') or 0)+1) if operation else None
        progress = units*25 if operation else min(100, run['progress'] + 24)
        label = operation['demo_stages'][units-1] if operation else {
            'consensus_rankings': ['FantasyPros simulated', 'Draft Sharks simulated', 'Yahoo simulated', 'Publication validation simulated'],
            'injury_reports': ['Phase checks simulated', 'Injury intake simulated', 'Story preparation simulated', 'Report validation simulated'],
            'website_publisher': ['Approved source discovery simulated', 'Fingerprint checks simulated', 'Local change plan simulated', 'Readiness validation simulated']
        }.get(run['workflow'],['Validate simulated inputs','Process simulated work','Validate simulated output','Finish simulation'])[min(3, progress // 25)]
        if operation:
            self.store.execute('UPDATE runs SET completed_units=?,total_units=4 WHERE id=?',(units,run['id']))
        if progress >= 100:
            outcome = parameters.get('outcome', 'success')
            if outcome == 'approval':
                self.store.transition(run['id'], 'APPROVAL_REQUIRED', 'DEMO awaiting human approval (simulation only)',
                                      progress=100 if operation else 95, approval='pending')
            elif outcome == 'failure':
                self.store.transition(run['id'], 'FAILED', 'DEMO simulated failure', error='Simulated source unavailable', progress=100)
            else:
                self.store.execute("UPDATE runs SET verification_state='simulated' WHERE id=?",(run['id'],))
                self.store.transition(run['id'], 'SUCCESS', 'DEMO completed; no source files changed', progress=100)
            self.next_step.pop(run['id'], None)
        else:
            self.store.transition(run['id'], 'RUNNING', 'DEMO: ' + label, progress=progress)
            self.next_step[run['id']] = time.monotonic() + self.step_seconds




    def record_progress(self, run_id, stage, completed=None, total=None):
        """Accept measured work units; elapsed time alone is never a percentage."""
        run=self.store.run(run_id)
        if run['state']!='RUNNING':
            raise ValueError('Progress requires a running job')
        if completed is None or total is None:
            self.store.execute("UPDATE runs SET completed_units=NULL,total_units=NULL,progress_kind='unknown' WHERE id=?",(run_id,))
            self.store.transition(run_id,'RUNNING',stage,progress_kind='unknown')
        else:
            if not isinstance(completed,int) or not isinstance(total,int) or total<=0 or not 0<=completed<=total:
                raise ValueError('Measured progress requires valid completed/total units')
            self.store.transition(run_id,'RUNNING',stage,progress=round(100*completed/total),
                progress_kind='simulated' if run['mode']=='demo' else 'measured',completed_units=completed,total_units=total)

    def save_schedule(self, workflow, config, now=None):
        reject_pending(workflow)
        if workflow not in self.workflows and workflow not in self.operations:
            raise ValueError('Unknown workflow')
        if config.get('mode') not in ('demo', 'read_only'):
            raise PermissionError('Production schedules are locked')
        interval = int(config['interval_minutes'])
        if not 1 <= interval <= 525600:
            raise ValueError('Interval must be 1â€“525600 minutes')
        days = [int(d) for d in config.get('weekdays', range(7))]
        if not days or any(d not in range(7) for d in days):
            raise ValueError('Choose weekdays 0 (Monday) through 6 (Sunday)')
        config = dict(config, interval_minutes=interval, weekdays=days, enabled=bool(config['enabled']))
        table,key = ('operation_schedules','operation_id') if workflow in self.operations else ('schedules','workflow')
        self.store.execute(f'UPDATE {table} SET config=?,last_checked=? WHERE {key}=?',
                           (json.dumps(config), (now or datetime.now(timezone.utc)).isoformat(), workflow))
        self.store.event(dict(workflow=workflow, mode=config['mode']), 'Schedule configuration saved', data=config)

    def scheduling_tick(self, now=None):
        if self.paused or self.draining:
            return
        now = now or datetime.now(timezone.utc)
        self.operation_scheduling_tick(now)
        schedules = [dict(row,table='schedules',key='workflow') for row in self.store.rows('SELECT * FROM schedules')]
        schedules += [dict(row,workflow=row['operation_id'],table='operation_schedules',key='operation_id')
                      for row in self.store.rows('SELECT * FROM operation_schedules')]
        for schedule in schedules:
            config = json.loads(schedule['config'])
            previous = datetime.fromisoformat(schedule['last_checked'])
            interval = timedelta(minutes=config['interval_minutes'])
            if now < previous + interval:
                continue
            # A single summarized missed-window record avoids replaying thousands of missed jobs.
            count = int((now - previous) / interval)
            slot = previous + count * interval
            self.store.execute(f"UPDATE {schedule['table']} SET last_checked=? WHERE {schedule['key']}=?", (slot.isoformat(), schedule['workflow']))
            if not config['enabled']:
                continue
            if count > 1:
                self._slot(schedule['workflow'], previous.isoformat() + '/' + slot.isoformat(), f'MISSED {count-1} slots; no catch-up')
            eligible_day = slot.astimezone(ZoneInfo('America/New_York')).weekday() in config['weekdays']
            if (now - slot).total_seconds() > 60 or not eligible_day:
                self._slot(schedule['workflow'], slot.isoformat(), 'MISSED or excluded weekday; no catch-up')
                continue
            if config['mode'] == 'real':
                self._slot(schedule['workflow'], slot.isoformat(), 'BLOCKED production lock')
                continue
            if count > 1:
                self._slot(schedule['workflow'], slot.isoformat(), 'MISSED while closed/asleep; explicit next slot only')
                continue
            if self.store.rows('SELECT 1 FROM schedule_slots WHERE workflow=? AND slot=?', (schedule['workflow'], slot.isoformat())):
                continue
            try:
                run = self.submit(schedule['workflow'], config['mode'], dict(season=self.app['season'], week=self.app['week']),trigger='scheduled')
                self._slot(schedule['workflow'], slot.isoformat(), f'QUEUED or deduplicated #{run}')
            except Exception as exc:
                self._slot(schedule['workflow'], slot.isoformat(), 'BLOCKED: ' + str(exc))

    def _slot(self, workflow, slot, outcome):
        self.store.execute('INSERT OR IGNORE INTO schedule_slots VALUES(?,?,?)', (workflow, slot, outcome))
        self.store.event(dict(workflow=workflow, mode='schedule'), outcome, data=dict(slot=slot))


    def _loop(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
                self.scheduling_tick()
            except Exception as exc:
                self.store.event({}, 'Controller error: ' + str(exc), 'ERROR')
                self.store.problem('Controller error: '+str(exc))
            self.wake.wait(0.4)
            self.wake.clear()

    def shutdown(self):
        if self.manual_acceptance:self.manual_acceptance.close('Controller shutdown; no new acceptance admission')
        self.stop_event.set()
        self.wake.set()
        self.inspector.cancel()
        if self.thread:
            self.thread.join(timeout=4)
            if self.thread.is_alive():
                return False
        if self.executor:
            self.executor.shutdown(wait=True)
            self.executor=None
        for run_id in list(self.production_jobs):
            run=self.store.run(run_id)
            self._advance_operation(run,json.loads(run['parameters']))
        self.store.recover(preserve_pending=self.draining)
        return True
