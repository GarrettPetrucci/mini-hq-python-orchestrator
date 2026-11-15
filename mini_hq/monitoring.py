"""Operation monitoring projections. Inspections and demos never become executions."""
import json
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from .config import operation_period
from .store import ACTIVE
from .department_catalog import display_number, entry_for

UNKNOWN='Unknown'
WEBSITE_STAGES=[('producer_authenticated','1. Producer output authenticated'),
                ('sync_approved','2. Approved for website synchronization'),
                ('local_synchronized','3. Local website synchronized'),
                ('deployment_requested','4. Public deployment requested'),
                ('deployment_verified','5. Public deployment independently verified')]


def parse_time(value):
    try:
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        return parsed if parsed.tzinfo is not None else None
    except (ValueError,AttributeError,TypeError):
        return None


def progress_percent(run):
    if run.get('progress_kind')=='simulated' and run.get('mode')!='demo':
        return None
    completed,total=run.get('completed_units'),run.get('total_units')
    if run.get('progress_kind') in ('measured','simulated') and isinstance(total,int) and total>0 and isinstance(completed,int) and 0<=completed<=total:
        return round(100*completed/total)
    # Phase 1 demo history remains visibly simulated, not upgraded to real measurements.
    if run.get('mode')=='demo' and run.get('progress_kind')=='simulated':
        return max(0,min(100,run['progress']))
    return None


def object_value(value):
    """Tolerate missing/legacy evidence without upgrading it to verification."""
    if isinstance(value,dict):
        return value
    try:
        result=json.loads(value or '{}')
        return result if isinstance(result,dict) else {}
    except (ValueError,TypeError):
        return {}


def assigned_employee(operation,app=None):
    """Current display assignment only. Never writes a worker identity onto a run."""
    options=(app or {}).get('small_abby',{}).get('assigned_options',(1,2))
    if operation and operation.get('option') in (1,2) and operation['option'] in options:
        return 'Abby'
    return (operation or {}).get('employee','Unassigned')


def verified_execution(run):
    result=object_value(run.get('result'))
    return (run.get('mode')=='real' and run.get('state')=='SUCCESS'
            and run.get('verification_state')=='verified'
            and result.get('execution_verified') is True
            and result.get('execution_state')=='completed')


def execution_label(run):
    mode,state=run.get('mode'),run.get('state',UNKNOWN)
    if mode=='demo':
        return 'DEMO '+state
    if mode=='read_only':
        return 'INSPECTION '+('COMPLETE' if state=='SUCCESS' else state)
    if state=='SUCCESS' and verified_execution(run):return 'VERIFIED SUCCESS'
    if state=='SUCCESS' and object_value(run.get('result')).get('launcher')=='subprocess':
        if object_value(run.get('result')).get('producer_step_state')=='OK':return 'Completed'
        return 'Completed (exit 0)'
    if state=='SUCCESS':
        return 'VERIFIED SUCCESS' if verified_execution(run) else 'UNVERIFIED COMPLETION'
    if state=='DISABLED' and object_value(run.get('result')).get('skipped_authenticated'):
        return 'SKIPPED — saved publication'
    return state


def elapsed_seconds(run,now=None):
    execution=object_value(run.get('result'))
    if execution.get('launcher')=='subprocess' and execution.get('execution'):
        value=execution['execution'].get('elapsed_seconds')
        return max(0,int(value)) if type(value) in (int,float) else None
    start=parse_time(run.get('started_at'))
    if not start:
        return None
    end=parse_time(run.get('ended_at'))
    if not end and run.get('state')!='RUNNING':
        # A deferred/requeued request's first started_at is not continuous work.
        return None
    return max(0,int(((end or now or datetime.now(timezone.utc))-start).total_seconds()))


def duration_label(seconds):
    return UNKNOWN if seconds is None else f'{seconds//60}m {seconds%60:02d}s'


def display_time(value):
    parsed=parse_time(value)
    return parsed.astimezone(ZoneInfo('America/New_York')).strftime('%b %d, %Y · %I:%M:%S %p %Z') if parsed else UNKNOWN


def run_presentation(run,operations,app=None,now=None,controller_observed=False):
    """Derived run facts; current assignment and historical worker remain separate."""
    registry={op['id']:op for op in operations}
    op=registry.get(run.get('operation_id'))
    from .department_catalog import PENDING_ID, manual_visual_operation
    if run.get('operation_id')==PENDING_ID:op=manual_visual_operation(operations,PENDING_ID)
    parameters=object_value(run.get('parameters'))
    result=object_value(run.get('result'))
    resolved=object_value(parameters.get('resolved_period'))
    report=resolved.get('reporting_week',parameters.get('week'))
    completed=resolved.get('completed_game_week')
    semantics=(op or {}).get('period_semantics')
    if semantics in ('completed','completed_legacy'):
        if not resolved:
            completed=report-1 if isinstance(report,int) and report>1 else None
    else:
        # The calendar context also includes a preceding game week for report /
        # season operations. It is not the period those operations execute on.
        completed=None
    execution_week=resolved.get('execution_week',None if semantics=='season' else (completed or 1) if semantics=='completed_legacy' else completed if semantics=='completed' else report)
    period=f"{parameters.get('season',UNKNOWN)} · reporting Week {report if report is not None else UNKNOWN}"
    if op and op['period_semantics']=='season':
        period+= ' · season-wide master'
    elif completed is not None:
        period+=f' · completed game Week {completed}'
    if parameters.get('phase'):
        period+=' · '+str(parameters['phase'])
    mode=run.get('mode',UNKNOWN)
    raw_state=run.get('state',UNKNOWN)
    running=mode=='real' and raw_state=='RUNNING' and controller_observed
    seconds=elapsed_seconds(run,now)
    return dict(run_id=run['id'],operation_id=run.get('operation_id'),option=op['option'] if op else None,
        display_number='3002' if run.get('operation_id')==PENDING_ID else display_number(op),presentation_department=entry_for(op).department if entry_for(op) else None,
        operation=op['name'] if op else run['workflow'].replace('_',' ').title()+' (legacy)',
        label=f"#{display_number(op)} {op['short_name']}" if op else run['workflow'].replace('_',' ').title()+' (legacy)',
        employee=assigned_employee(op,app),recorded_worker=run.get('employee_label') or 'Not recorded',
        employee_activity='Working' if running else 'Not observed working',
        mode={'real':'REAL','read_only':'SCAN','demo':'DEMO'}.get(mode,mode),actual_mode=mode,
        state=execution_label(run),request_state=raw_state,verification=run.get('verification_state','unknown'),
        verified=verified_execution(run),stage=run.get('message') or UNKNOWN,
        waiting_reason=run.get('message') if raw_state in ('QUEUED','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED') else '',
        error=run.get('error') or result.get('error'),elapsed_seconds=seconds,elapsed=duration_label(seconds),
        percent=progress_percent(run),indeterminate=raw_state=='RUNNING' and progress_percent(run) is None,
        period=period,season=parameters.get('season'),reporting_week=report,completed_game_week=completed,execution_week=execution_week,
        requested_at=run.get('created_at'),started_at=run.get('started_at'),ended_at=run.get('ended_at'),
        log_path=run.get('log_path') or 'Not recorded',trigger=run.get('trigger','unknown'),
        created_at=run.get('created_at'),display_period=period_label(run,op))


def scheduler_presentation(store,app=None,controller=None,now=None):
    """Observe the existing owner. This never configures, starts or dispatches it."""
    from .weekly import automation_enabled
    now=now or datetime.now(timezone.utc)
    enabled=automation_enabled(store)
    thread=getattr(controller,'thread',None)
    observed=bool(thread and thread.is_alive() and not controller.stop_event.is_set())
    paused=controller.paused if observed else store.setting('scheduling_paused',False)
    draining=bool(observed and controller.draining)
    due=None
    reason='Controller health unobserved'
    if observed:
        reason='Scheduling paused' if paused else 'Controller draining' if draining else 'Automation disabled' if not enabled else ''
        if enabled and not paused and not draining:
            try:
                from .periods import calendar_for,resolve,next_tuesday
                due=next_tuesday(now)
                resolve(dict(period_semantics='completed'),{},calendar=calendar_for(app['source_project']),now=due,selection='automatic')
            except (ValueError,OSError,KeyError,TypeError) as exc:
                due=None
                reason='Calendar eligibility unavailable: '+str(exc)
    state='enabled' if enabled else 'disabled'
    summary=f'2001 automation {state} · startup catch-up {state}'
    if reason:
        summary+=' · '+reason
    next_label=('Next eligibility: '+due.astimezone(ZoneInfo('America/New_York')).strftime('%a %b %d, %I:%M %p %Z')
                +' · producer validates and executes') if due else 'Next eligibility unconfirmed · '+reason
    return dict(observed=observed,enabled=enabled,paused=paused,draining=draining,
                health='Controller observed running' if observed else 'Controller health unobserved',
                next_eligibility=due.isoformat() if due else None,next_label=next_label,summary=summary)


# JSON predicates restrict verified history in SQLite; the Python predicate remains
# the common authority for labels. No old history is rewritten to satisfy these rules.
# json_extract(true) returns integer 1, just like JSON's numeric 1. Require the
# original JSON boolean type to match the controller's `is True` contract.
VERIFIED_SQL="""mode='real' AND state='SUCCESS' AND verification_state='verified'
 AND json_type(CASE WHEN json_valid(result) THEN result ELSE '{}' END,'$.execution_verified')='true'
 AND json_extract(CASE WHEN json_valid(result) THEN result ELSE '{}' END,'$.execution_state')='completed'"""


def completed_execution(run):
    result=object_value(run.get('result'))
    return verified_execution(run) or (run.get('mode')=='real' and run.get('state')=='SUCCESS'
        and result.get('launcher')=='subprocess' and result.get('execution_state')=='completed'
        and ((type(result.get('exit_code')) is int and result['exit_code']==0)
             or result.get('producer_step_state')=='OK'))


def period_label(run,operation=None):
    params=object_value(run.get('parameters'));resolved=object_value(params.get('resolved_period'))
    season=params.get('season');week=resolved.get('reporting_week',params.get('week'))
    if type(season) is not int or not 2000<=season<=2100:return UNKNOWN
    if (operation or {}).get('period_semantics')=='season':return f'{season} Season'
    if type(week) is not int or not 1<=week<=18:return UNKNOWN
    label=f'{season} W{week:02d}'
    if (operation or {}).get('period_semantics')=='completed':
        game=resolved.get('completed_game_week',week-1 if week>1 else None)
        label+=f' / G{game:02d}' if type(game) is int else ' / No game'
    if params.get('phase') in ('WEDNESDAY','SATURDAY'):label+=' · '+('Wed' if params['phase']=='WEDNESDAY' else 'Sat')
    return label


def issue_projection(store,operations,app,now,completed):
    """Derived attention, never DB mutation or publication verification."""
    registry={op['id']:op for op in operations};open_issues=[];resolved=[]
    runs={r['id']:r for r in store.rows('SELECT * FROM runs ORDER BY id DESC')}
    issues=store.rows('SELECT * FROM attention ORDER BY id DESC')
    actionable_ids={i.get('run_id') for i in issues if not i.get('acknowledged_at')}
    def integrity_warning(text):
        text=str(text or '').lower()
        return ('unfinished' in text and ('transaction' in text or 'publication' in text)) or any(
            term in text for term in ('recovery_required','rollback failed','integrity violation'))
    try:
        from .periods import resolve,calendar_for
        current=resolve(dict(period_semantics='report'),{},calendar=calendar_for(app['source_project']),now=now,selection='automatic')
        current_key=(current['season'],current['reporting_week'])
    except (ValueError,KeyError,TypeError,OSError):current_key=None
    for original in issues:
        issue=dict(original);run=runs.get(issue.get('run_id'));reason=None
        if run:
            params=object_value(run.get('parameters'));result=object_value(run.get('result'));op=registry.get(run.get('operation_id'))
            keys=('season',) if (op or {}).get('period_semantics')=='season' else ('season','week','phase')
            reliable=period_label(run,op)!=UNKNOWN
            same=lambda other:reliable and other.get('operation_id')==run.get('operation_id') and all(object_value(other.get('parameters')).get(k)==params.get(k) for k in keys)
            durable=(result.get('execution_state') in ('review_required','interrupted','interrupted_or_failed') and result.get('writer_started') is not False)
            durable=durable or integrity_warning(run.get('error'))
            execution=result.get('execution') or {}
            for log_key in ('stdout_path','stderr_path'):
                if not execution.get(log_key):continue
                from .diagnostics import read_log
                root=getattr(store,'directory',__import__('pathlib').Path(__file__).resolve().parents[1]/'runtime')
                recorded=read_log(execution[log_key],root/'logs').lower()
                durable=durable or integrity_warning(recorded)
            if issue.get('acknowledged_at') and not durable:continue
            newer=[r for r in runs.values() if r['id']>run['id'] and r.get('mode')=='real' and same(r)]
            match=next((r for r in completed if r['id']>run['id'] and same(r)),None)
            if not durable and match:reason='Resolved by successful matching run #'+str(match['id'])
            elif not durable and any(r['state']=='FAILED' and r['id'] in actionable_ids for r in newer):
                latest=next(r for r in newer if r['state']=='FAILED' and r['id'] in actionable_ids)
                reason='Superseded by later failed attempt #'+str(latest['id'])+'; its issue remains independently visible'
            elif not durable and reliable and current_key and (params.get('season'),params.get('week'))!=current_key:
                later=next((r for r in completed if r['id']>run['id'] and r.get('operation_id')==run.get('operation_id') and
                    (object_value(r['parameters']).get('season'),object_value(r['parameters']).get('week'))==current_key and
                    object_value(r['parameters']).get('phase')==params.get('phase')),None)
                if later:reason='Historical-period attempt; current-period success #'+str(later['id'])
            issue.update(operation_id=run.get('operation_id'),display_number=display_number(op),
                operation=(op or {}).get('short_name') or (op or {}).get('name') or run['workflow'],
                period=period_label(run,op),run_state=run['state'],requires_review=durable)
        elif issue.get('acknowledged_at'):continue
        elif issue['message'].startswith('Weekly catch-up reconciliation failed: Producer lock exists:'):
            later=next((r for r in completed if r.get('operation_id')=='refresh_weekly_data' and r.get('ended_at') and r['ended_at']>issue['created_at']),None)
            if later:reason='Later Weekly completion passed producer admission: #'+str(later['id'])
        if reason:resolved.append(dict(issue,resolution=reason))
        else:open_issues.append(issue)
    return open_issues,resolved


def operation_summary(store,operation,parameters,now=None):
    now=now or datetime.now(timezone.utc)
    keys=('season',) if operation['period_semantics']=='season' else ('season','week')
    if operation['option'] in (3,4,5,6) and parameters.get('phase'):
        keys+=('phase',)
    clause='operation_id=?'+''.join(f" AND json_extract(parameters,'$.{key}')=?" for key in keys)
    values=(operation['id'],*(parameters.get(key) for key in keys))
    latest=store.rows("SELECT * FROM runs WHERE "+clause+" AND mode='real' ORDER BY id DESC LIMIT 1",values)
    verified=store.rows('SELECT * FROM runs WHERE '+clause+' AND '+VERIFIED_SQL+' ORDER BY id DESC LIMIT 1',values)
    evidence=evidence_for(store,operation,parameters)
    return dict(last_attempt=latest[0]['created_at'] if latest else None,
                last_verified_execution=verified[0]['ended_at'] if verified else None,
                freshness=freshness(operation,evidence,now),evidence=evidence,
                evidence_checked_at=(evidence or {}).get('cached_at'))


def activity_snapshot(store,operations,app=None,controller=None,now=None,history_before=None):
    """Bounded history + all pending work, called by the presentation worker only."""
    now=now or datetime.now(timezone.utc)
    scheduler=scheduler_presentation(store,app,controller,now)
    active=store.rows('SELECT * FROM runs WHERE state IN (?,?,?,?) ORDER BY id DESC',ACTIVE)
    history=store.rows('SELECT * FROM runs WHERE id<? ORDER BY id DESC LIMIT 80',(history_before,)) if history_before is not None else store.rows('SELECT * FROM runs ORDER BY id DESC LIMIT 80')
    older=bool(history and store.rows('SELECT id FROM runs WHERE id<? LIMIT 1',(history[-1]['id'],)))
    successes=store.rows('SELECT * FROM runs WHERE '+VERIFIED_SQL+' ORDER BY id DESC LIMIT 20')
    completed=[r for r in store.rows("SELECT * FROM runs WHERE mode='real' AND state='SUCCESS' ORDER BY id DESC") if completed_execution(r)]
    recent=[r for r in completed if parse_time(r.get('ended_at')) and timedelta(0)<=now-parse_time(r['ended_at'])<=timedelta(hours=24)]
    attention,resolved=issue_projection(store,operations,app,now,completed)
    project=lambda run:run_presentation(run,operations,app,now,scheduler['observed'])
    summary=None
    if successes:
        op=next((op for op in operations if op['id']==successes[0].get('operation_id')),None)
        if op:
            summary=operation_summary(store,op,object_value(successes[0]['parameters']),now)
    return dict(observed_at=now.isoformat(),scheduler=scheduler,active=[project(r) for r in active],
                history=[project(r) for r in history],verified=[project(r) for r in successes],
                attention=attention,resolved_issues=resolved,recent_successes=[project(r) for r in recent],success_window='Last 24 hours',
                latest_summary=summary,history_before=history_before,history_has_older=older,
                revision=store.rows('SELECT MAX(id) AS revision FROM events')[0]['revision'])


def run_details(store,run_id,operations,app=None,now=None):
    rows=store.rows('SELECT * FROM runs WHERE id=?',(run_id,))
    if not rows:
        return None
    run=rows[0]
    op=next((op for op in operations if op['id']==run.get('operation_id')),None)
    parameters=object_value(run.get('parameters'))
    try:summary=operation_summary(store,op,parameters,now) if op else None
    except (ValueError,KeyError,TypeError):summary=None
    summary=summary or dict(last_attempt=None,last_verified_execution=None,freshness=UNKNOWN,evidence=None,evidence_checked_at=None)
    events=store.rows('SELECT * FROM events WHERE run_id=? ORDER BY id DESC LIMIT 500',(run_id,))
    from .diagnostics import process_evidence
    ordered=list(reversed(events))
    root=getattr(store,'directory',None)
    diagnostics=process_evidence(run,ordered,root/'logs' if root is not None else __import__('pathlib').Path(__file__).resolve().parents[1]/'runtime/logs')
    return dict(run=run,view=run_presentation(run,operations,app,now),events=ordered,summary=summary,diagnostics=diagnostics)


def department_rows(store,workflows,mode,operations):
    rows=[]
    for workflow in workflows:
        latest=store.rows('SELECT * FROM runs WHERE workflow=? AND mode=? ORDER BY id DESC LIMIT 1',(workflow['id'],mode))
        run=latest[0] if latest else None
        supported=any(op['department']==workflow['id'] and op['production_enabled'] for op in operations)
        state='DISABLED' if mode=='real' and not supported else execution_label(run) if mode=='real' and run else run['state'] if run else 'IDLE'
        rows.append((workflow['id'],workflow['name'],state,run['message'] if run else 'Production disabled' if mode=='real' and not supported else 'Ready for manual request'))
    return rows


def legacy_dashboard_data(store,workflows,operations,selection):
    """Preserve the legacy dashboard's useful data without polling it on Tk."""
    workflow=selection['workflow']
    inspections=store.rows('SELECT * FROM inspections WHERE workflow=?',(workflow,))
    verified=store.rows("SELECT updated_at,result FROM runs WHERE workflow=? AND mode='read_only' AND json_extract(CASE WHEN json_valid(result) THEN result ELSE '{}' END,'$.verified')=1 ORDER BY id DESC LIMIT 1",(workflow,))
    authenticated=dict(object_value(verified[0]['result']),recorded_at=verified[0]['updated_at']) if verified else None
    evidence=dict(latest_inspection=object_value(inspections[0]['result']) if inspections else 'Never inspected',last_authenticated_output=authenticated or 'No authenticated output recorded')
    parameters=selection['parameters']
    evidence['operation_inspections']={f"#{display_number(op)} {op['name']}":evidence_for(store,op,parameters) or 'Unknown — not inspected' for op in operations if op['department']==workflow} if parameters else 'Select a valid season/report week to view operation evidence'
    detail=None
    if selection['run_id']:
        found=store.rows('SELECT * FROM runs WHERE id=?',(selection['run_id'],))
        if found:
            run=found[0]
            for key in ('parameters','result'):
                if run[key]:run[key]=object_value(run[key])
            events=store.rows('SELECT timestamp,state,message,data FROM events WHERE run_id=? ORDER BY id DESC LIMIT 500',(selection['run_id'],))
            detail=dict(run=run,events=list(reversed(events)))
    if detail is None:
        histories=store.rows("SELECT mode,state,MAX(updated_at) AS timestamp FROM runs WHERE workflow=? AND state IN ('SUCCESS','FAILED') GROUP BY mode,state",(workflow,))
        detail=dict(workflow=next(w for w in workflows if w['id']==workflow),last_executions=histories)
    return dict(selection=selection,workers=department_rows(store,workflows,selection['mode'],operations),
                runs=store.recent(),events=store.rows('SELECT * FROM events ORDER BY id DESC LIMIT 150'),
                schedules=store.rows('SELECT * FROM schedules'),slots=store.rows('SELECT * FROM schedule_slots ORDER BY slot DESC LIMIT 50'),
                evidence=evidence,detail=detail)


def progress_label(run):
    percent=progress_percent(run)
    if percent is None:
        return 'Indeterminate' if run['state'] in ACTIVE else 'Not measured'
    return f"{percent}%"+(' simulated' if run['mode']=='demo' else ' of inspection' if run['mode']=='read_only' else '')


def evidence_for(store, operation, parameters):
    if operation['option']==1:
        rows=store.rows('SELECT decision,checked_at FROM reconciliation WHERE operation_id=? AND context=?',
                       (operation['id'],f"{parameters['season']}:{parameters['week']}"))
        if rows:
            result=json.loads(rows[0]['decision'])
            if 'verified' in result or result.get('error'):
                return dict(result,cached_at=rows[0]['checked_at'])
    phase=(parameters.get('phase') or '') if operation['option'] in (3,4,5,6) else ''
    if operation['period_semantics']=='season':
        rows=store.rows('SELECT * FROM operation_inspections WHERE operation_id=? AND season=? ORDER BY inspected_at DESC LIMIT 1',
            (operation['id'],parameters['season']))
    else:
        rows=store.rows('SELECT * FROM operation_inspections WHERE operation_id=? AND season=? AND week=? AND phase=?',
        (operation['id'],parameters['season'],parameters['week'],phase))
    if rows:
        return dict(json.loads(rows[0]['result']),cached_at=rows[0]['inspected_at'])
    # Preserve useful Phase 1 inspection evidence without reassigning its run history.
    legacy={'build_consensus_rankings':'consensus_rankings','render_all_team_injuries':'injury_reports','sync_den_website':'website_publisher'}.get(operation['id'])
    if legacy:
        for row in store.rows('SELECT result,inspected_at FROM inspections WHERE workflow=?',(legacy,)):
            result=json.loads(row['result'])
            if (result.get('season'),result.get('week'))==(parameters['season'],parameters['week']) and not phase:
                return dict(result,cached_at=row['inspected_at'],origin='Phase 1 department inspection; no operation execution inferred')
    return None


def next_schedule(schedule, now):
    if not schedule:
        return 'Not Configured',None
    config=json.loads(schedule['config'])
    if not config.get('enabled'):
        return 'Not Configured (disabled)',None
    if config.get('mode')=='real':
        return 'Disabled — production lock',None
    anchor=parse_time(schedule['last_checked'])
    minutes=config.get('interval_minutes')
    days=config.get('weekdays',[])
    if anchor is None or not isinstance(minutes,int) or minutes<1 or not days:
        return 'Unknown — invalid schedule',None
    interval=timedelta(minutes=minutes)
    step=max(1,int((now-anchor)/interval)+1)
    candidate=anchor+step*interval
    # Repeat patterns whose interval is a whole number of weeks may never hit a selected day.
    for _ in range(10081):
        if candidate.astimezone(ZoneInfo('America/New_York')).weekday() in days:
            return config['mode'],candidate
        candidate+=interval
    return 'No eligible slot configured',None


def freshness(operation,evidence,now):
    if not evidence or not evidence.get('verified'):
        return UNKNOWN
    times=[]
    for publication in evidence.get('publications',[]):
        if publication.get('authenticated'):
            timestamp=parse_time(publication.get('published_at') or publication.get('metadata',{}).get('created_at'))
            if timestamp:
                times.append(timestamp)
    if not times:
        return 'Verified output; age Unknown'
    age=(now-max(times)).total_seconds()/3600
    if age<0:
        return 'Unknown — future source timestamp'
    target=operation['refresh_policy'].get('target_hours')
    prefix=('Within target' if age<=target else 'Beyond target') if target else 'Verified saved output'
    suffix='; game availability required' if operation['refresh_policy'].get('requires_completed_game_availability') else ''
    period=f"Completed game Week {evidence['event_week']}: " if evidence.get('event_week') else ''
    return period+f'{prefix} ({age:.1f}h old)'+suffix


def dependency_status(store,operation,operations,parameters,mode='read_only'):
    statuses=[]
    for dependency in operation['dependencies']:
        if dependency.get('operation'):
            target=operations[dependency['operation']]
            if mode=='demo':
                statuses.append(f"DEMO requires #{display_number(target)} (simulation)")
                continue
            evidence=evidence_for(store,target,parameters)
            if not evidence:
                state='Unknown — not inspected'
            elif not evidence.get('verified'):
                state='Missing / invalid output'
            elif 'phase' in dependency.get('match',[]) and (not parameters.get('phase') or evidence.get('phase')!=parameters['phase']):
                state='Unknown — phase not bound / mismatch'
            else:
                state='Valid saved output'
            statuses.append(f"#{display_number(target)}: {state}")
        else:
            evidence=evidence_for(store,operation,parameters) or {}
            stages=evidence.get('website_tracking',{})
            statuses.append(stages.get('sync_approved','Approved authenticated outputs required — Unknown'))
    return '; '.join(statuses) or 'No configured prerequisite'


def operation_rows(store,operations,parameters,mode='read_only',now=None,app=None,scheduler=None,*,board_scope=False):
    now=now or datetime.now(timezone.utc)
    registry={op['id']:op for op in operations}
    rows=[]
    # Mode and period filters prevent a demo or another week masquerading as current production.
    schedules={row['operation_id']:row for row in store.rows('SELECT * FROM operation_schedules')}
    for operation in operations:
        period_keys=('season',) if operation['period_semantics']=='season' and not board_scope else ('season','week')
        phase=parameters.get('phase') if operation['option'] in (3,4,5,6) else None
        clause='operation_id=?'+''.join(f" AND json_extract(parameters,'$.{key}')=?" for key in period_keys)
        values=(operation['id'],*(parameters.get(key) for key in period_keys))
        if phase:
            clause+=" AND json_extract(parameters,'$.phase')=?"
            values+= (phase,)
        runs=store.rows('SELECT * FROM runs WHERE '+clause+' AND mode=? ORDER BY id DESC LIMIT 1',(*values,mode))
        latest=runs[0] if runs else None
        # Only a real execution with explicit post-run verification could populate this field.
        successes=store.rows('SELECT * FROM runs WHERE '+clause+' AND '+VERIFIED_SQL+' ORDER BY id DESC LIMIT 1',values)
        verified=successes[0] if successes else None
        evidence=evidence_for(store,operation,parameters) if mode!='demo' else None
        schedule_label,due=next_schedule(schedules.get(operation['id']),now)
        seconds=max(0,int((due-now).total_seconds())) if due else None
        countdown=f'{seconds//3600}h {(seconds%3600)//60:02d}m {seconds%60:02d}s' if due else 'Not Configured'
        state='DISABLED' if mode=='real' and not operation['production_enabled'] else latest['state'] if latest else 'IDLE'
        if mode=='real' and latest and latest['state']=='SUCCESS':
            state=execution_label(latest)
        if operation['option']==1 and mode=='real':
            from .periods import next_tuesday
            from .weekly import automation_enabled
            due=next_tuesday(now)
            schedule_label='Tuesday 09:00 eligibility' if automation_enabled(store) else 'Tuesday eligibility (disabled)'
            if store.setting('scheduling_paused',False):
                schedule_label+='; paused'
            seconds=max(0,int((due-now).total_seconds()))
            countdown=f'{seconds//3600}h {(seconds%3600)//60:02d}m'
            if scheduler is not None:
                due=parse_time(scheduler['next_eligibility'])
                schedule_label=scheduler['next_label']
                seconds=max(0,int((due-now).total_seconds())) if due else None
                countdown=f'{seconds//3600}h {(seconds%3600)//60:02d}m' if due else 'Unconfirmed'
                # next_label already includes the timestamp and gate wording.
                due=None
        if operation['option']==2 and mode=='real':
            due=None
            schedule_label='Disabled; no automatic production policy activated'
            countdown='Not scheduled'
        if latest and mode=='demo':
            state='DEMO '+state
        elif latest and mode=='read_only':
            state='INSPECTION '+state
        stages=(evidence or {}).get('website_tracking',{})
        website=' | '.join(f'{i}: {stages.get(key,UNKNOWN)}' for i,(key,_) in enumerate(WEBSITE_STAGES,1)) if operation['option'] in (13,14) else 'Not applicable'
        rows.append(dict(operation_id=operation['id'],option=operation['option'],display_number=display_number(operation),
            presentation_department=entry_for(operation).department,operation=operation['name'],employee=assigned_employee(operation,app),
            status=state,last_attempt=(('DEMO ' if mode=='demo' else 'Inspection ' if mode=='read_only' else '')+latest['created_at']) if latest else UNKNOWN,
            last_verified_execution=verified['ended_at'] if verified else UNKNOWN,
            next_execution=f"{schedule_label}: {due.astimezone(ZoneInfo('America/New_York')).strftime('%Y-%m-%d %H:%M:%S %Z')}" if due else schedule_label,
            countdown=countdown,freshness=freshness(operation,evidence,now) if mode!='demo' else 'Not applicable — DEMO',
            dependency_status=dependency_status(store,operation,registry,parameters,mode),website=website,
            evidence=evidence,period=operation_period(operation,parameters),run=latest))
    return rows


def operation_history(store,operation,operations,app=None,*,before=None,include_legacy=False,now=None,parameters=None):
    """Existing keyset page, optionally scoped to the Board's recorded request period."""
    clause='operation_id=?'
    values=(operation['id'],)
    if include_legacy:
        clause='('+clause+' OR (operation_id IS NULL AND workflow=?))'
        values+=(operation['department'],)
    if parameters:
        clause+=" AND json_extract(parameters,'$.season')=? AND json_extract(parameters,'$.week')=?"
        values+=(parameters['season'],parameters['week'])
    if before is not None:
        clause+=' AND id<?'
        values+=(before,)
    rows=store.rows('SELECT * FROM runs WHERE '+clause+' ORDER BY id DESC LIMIT 51',values)
    return dict(runs=[run_presentation(r,operations,app,now) for r in rows[:50]],
                before=before,has_older=len(rows)>50,include_legacy=include_legacy)


def operations_board_snapshot(store,operations,request,app,snapshot,now=None,*,runtime_cache=None):
    """Board view from existing authoritative tables. Called only by the reader worker.

    Every execution field uses recorded request season/week, including season-wide
    producers. Selection never changes scheduling or stored history.
    """
    now=now or datetime.now(timezone.utc)
    operations=sorted(operations,key=lambda op:op['option'])
    scheduler=snapshot['scheduler']
    parameters=request['parameters']
    period_sql="json_extract(parameters,'$.season')=? AND json_extract(parameters,'$.week')=?"
    period_values=(parameters['season'],parameters['week'])
    matching={r['id'] for r in store.rows('SELECT id FROM runs WHERE '+period_sql,period_values)}
    active_runs=[r for r in snapshot['active'] if r['run_id'] in matching]
    registry={op['id']:op for op in operations}
    schedules={r['operation_id']:r for r in store.rows('SELECT * FROM operation_schedules')}
    rows=operation_rows(store,operations,parameters,'real',now,app,scheduler,board_scope=True)
    from .board_runtime import RuntimeHistoryCache
    runtimes=(runtime_cache if runtime_cache is not None else RuntimeHistoryCache()).read(
        store,registry,snapshot.get('revision'),now,scheduler['observed'],parameters)
    priorities={'RUNNING':0,'QUEUED':1,'WAITING_FOR_DEPENDENCY':2,'APPROVAL_REQUIRED':3}
    for row in rows:
        op=registry[row['operation_id']]
        capable=op['option']==1 and op.get('production_enabled') is True
        active=[r for r in active_runs if r['operation_id']==op['id']]
        active.sort(key=lambda r:(r['actual_mode']!='real',priorities.get(r['request_state'],9),-r['run_id']))
        row.update(production_capable=capable,
            capability='Production adapter available · explicit confirmation required' if capable else 'Production disabled · adapter not integrated and separately approved',
            active=active,current=active[0] if active else None,
            next_reason=scheduler['next_label'] if capable else 'Production automation disabled',
            saved_authenticated=(row['evidence'] or {}).get('verified') is True)
        if op['option']==2:
            from . import profiles
            row.update(production_integrated=True,
                capability='Thin subprocess adapter; Run Now uses explicit confirmation and existing producer checks',
                manual_authorized=op.get('production_enabled') is True,
                automatic_authorized=profiles.authorized(store,op,'scheduled'))
        from . import data_policy
        data_scheduler=None
        if op['id'] in data_policy.OPERATIONS:
            data_scheduler=data_policy.presentation(store,op,app,scheduler,now)
            row.update(production_integrated=True,production_capable=data_scheduler['enabled'],
                automatic_authorized=data_scheduler['enabled'],next_reason=data_scheduler['next_label'])
            if op['option']!=2 or data_scheduler['enabled']:
                row['capability']='Subprocess launcher; scheduling '+('enabled' if data_scheduler['enabled'] else 'disabled')
        if op['id'] in ('refresh_player_usage','refresh_defense_vs_position'):
            # Shared dependency authorization; no independent clock schedule.
            manual=op.get('production_enabled') is True
            shared=data_policy.presentation(store,op,app,scheduler,now)
            automatic='After 2001' if shared['enabled'] else 'Off'
            row.update(production_integrated=True,manual_authorized=manual,production_capable=shared['enabled'],
                next_reason=shared['next_label'],
                automatic_authorized=shared['enabled'],manual_availability='Available' if manual else 'Unavailable',
                automatic_scheduling=automatic,
                capability='Installed shared statistics adapter; 2006 and 2007 refresh both products together. '
                    +('Manual: Available' if manual else 'Manual: Unavailable')
                    +' · Automatic: '+automatic+' · FFP eligibility and authenticated source checks required')
        if not row['saved_authenticated']:
            row['freshness']=UNKNOWN
        # Scans/demos and another reporting week's attempts cannot replace production.
        production=store.rows("SELECT * FROM runs WHERE operation_id=? AND mode='real' AND "+period_sql+" ORDER BY id DESC LIMIT 1",(op['id'],*period_values))
        attempts=store.rows("""SELECT * FROM runs WHERE operation_id=? AND mode='real' AND """+period_sql+"""
            AND started_at IS NOT NULL AND state!='DISABLED'
            AND COALESCE(json_extract(result,'$.skipped_authenticated'),0)!=1
            AND COALESCE(json_extract(result,'$.deferred'),0)!=1
            AND COALESCE(json_extract(result,'$.execution_state'),'')!='skipped'
            ORDER BY id DESC LIMIT 1""",(op['id'],*period_values))
        from .board_presenter import production_table_fields
        row_scheduler=dict(scheduler,enabled=False,next_eligibility=None) if op['option']==2 else scheduler
        if data_scheduler is not None:row_scheduler=data_scheduler
        row['table']=production_table_fields(row,production[0] if production else None,
                                             attempts[0] if attempts else None,row_scheduler)
        row['table'].update(runtimes[op['id']])
        row['latest_execution']=production[0] if production else None
        row['run_count']=store.rows("SELECT COUNT(*) AS n FROM runs WHERE operation_id=? AND mode='real' AND "+period_sql,(op['id'],*period_values))[0]['n']
        from .board_presenter import board_calendar_week
        if attempts:
            row['table']['last_ran']+='\nReporting Week '+str(parameters['week'])
        due=parse_time(row_scheduler.get('next_eligibility'))
        if due and row['table']['next_sort']:
            row['table']['next_run']+='\n'+board_calendar_week(row['table']['next_sort'],app)
    from .board_visuals import project_visuals, selected_visual, VISUALS, pipeline_activity, project_pipeline_data
    pipeline=pipeline_activity(store,parameters)
    project_pipeline_data(rows,pipeline,operations,app,now,scheduler['observed'])
    project_visuals(store,rows,operations,app,scheduler,now,pipeline,parameters)
    from .periods import resolve,calendar_for
    try:
        current=resolve(dict(period_semantics='report'),{},calendar=calendar_for(app['source_project']),now=now,selection='automatic')
        current_week=period_values==(current['season'],current['reporting_week'])
    except (ValueError,OSError,KeyError,TypeError):current_week=False
    for visual_row in rows:
        if visual_row['operation_id'] in VISUALS:
            visual_row['active']=[r for r in active_runs if r['operation_id']==visual_row['operation_id']]
            current=visual_row.get('current')
            if current and all(r['run_id']!=current['run_id'] for r in visual_row['active']):visual_row['active'].append(current)
        if not current_week and 'manual_availability' not in visual_row:
            visual_row['table'].update(next_run='—',next_sort='')
        elif visual_row['operation_id'] in VISUALS or visual_row['operation_id']==data_policy.STORIES:
            visual_row['table'].update(next_run='Not scheduled',next_sort='')
        visual_row['next_reason']=visual_row['table']['next_run']
        if 'technical_next' in visual_row:visual_row['technical_next']=visual_row['table']['next_run']
    from .department_catalog import board_operations
    visual_op=next((op for op in board_operations(operations) if op['id']==request.get('operation_id') and op['id'] in VISUALS),None)
    if visual_op:
        visual_row=next(r for r in rows if r['operation_id']==visual_op['id'])
        return dict(rows=rows,selected=selected_visual(store,visual_row,visual_op,request,operations,app,scheduler,now),
                    scheduler=scheduler,observed_at=now.isoformat(),parameters=dict(parameters))
    selected=registry.get(request.get('operation_id'))
    if not selected:
        return dict(rows=rows,selected=None,scheduler=scheduler,parameters=dict(parameters))
    row=next(r for r in rows if r['operation_id']==selected['id'])
    keys=('season','week')
    if selected['option'] in (3,4,5,6) and parameters.get('phase'):keys+=('phase',)
    clause='operation_id=?'+''.join(f" AND json_extract(parameters,'$.{key}')=?" for key in keys)
    values=(selected['id'],*(parameters.get(key) for key in keys))
    latest=store.rows('SELECT * FROM runs WHERE '+clause+' ORDER BY id DESC LIMIT 1',values)
    started=store.rows("SELECT * FROM runs WHERE "+clause+" AND mode='real' AND started_at IS NOT NULL ORDER BY id DESC LIMIT 1",values)
    view=lambda r:run_presentation(r,operations,app,now,scheduler['observed'])
    last=view(latest[0]) if latest else None
    real=view(row['run']) if row['run'] else None
    attention=[dict(issue) for issue in snapshot['attention'] if issue.get('run_id') in matching and
        store.rows('SELECT id FROM runs WHERE operation_id=? AND id=?',(selected['id'],issue['run_id']))]
    deps=[]
    for configured in selected['dependencies']:
        dep=dict(configured)
        target=registry.get(configured.get('operation'))
        if target:
            evidence=evidence_for(store,target,parameters)
            bound=not ('phase' in configured.get('match',[]) and
                       (not parameters.get('phase') or (evidence or {}).get('phase')!=parameters['phase']))
            dep.update(option=target['option'],display_number=display_number(target),name=target['name'],
                       status='Authenticated saved output' if (evidence or {}).get('verified') is True and bound else
                              'Unknown · phase not bound or mismatched' if not bound else 'Unknown · no authenticated saved output',
                       cached_evidence=evidence)
        else:
            dep.update(status='Configured authenticated-source approval gate; see independent website stages')
        deps.append(dep)
    history=operation_history(store,selected,operations,app,before=request.get('history_before'),
                              include_legacy=request.get('include_legacy',False),now=now,parameters=parameters)
    detail=None
    detail_id=request.get('run_id')
    if detail_id is None:
        live=next((r for r in row['active'] if r['actual_mode']=='real' and r['request_state']=='RUNNING'),None)
        detail_id=live['run_id'] if live else history['runs'][0]['run_id'] if history['runs'] else None
    if detail_id is not None:
        # A stale cross-operation selection must never populate this workspace.
        if detail_id in matching and store.rows('SELECT id FROM runs WHERE id=? AND operation_id=?',(detail_id,selected['id'])):
            detail=run_details(store,detail_id,operations,app,now)
            detail['summary']=dict(last_attempt=row['run']['created_at'] if row['run'] else None,
                last_verified_execution=row['last_verified_execution'] if row['last_verified_execution']!=UNKNOWN else None,
                freshness=row['freshness'],evidence=row['evidence'],evidence_checked_at=(row['evidence'] or {}).get('cached_at'))
    raw_schedule=schedules.get(selected['id'])
    generic=object_value((raw_schedule or {}).get('config'))
    generic_label,generic_due=next_schedule(raw_schedule,now)
    return dict(rows=rows,selected=dict(operation=selected,row=row,last_attempt=last,
                last_real=real,last_real_start=started[0]['started_at'] if started else None,
                dependencies=deps,attention=attention,history=history,run_detail=detail,
                generic_schedule=dict(config=generic,last_checked=(raw_schedule or {}).get('last_checked'),
                    label=generic_label,next_eligibility=generic_due.isoformat() if generic_due else None)),
                scheduler=scheduler,observed_at=now.isoformat(),parameters=dict(parameters))


def tv_model(store,operations,page=0,app=None,controller=None,now=None):
    return tv_from_snapshot(activity_snapshot(store,operations,app,controller,now),page)


def tv_from_snapshot(snapshot,page=0):
    """One legible slide at a time; shares Activity Center's derived issue state."""
    running=[r for r in snapshot['active'] if r['actual_mode']=='real' and r['request_state']=='RUNNING']
    issues=snapshot['attention'];recent=snapshot.get('recent_successes',[])
    slides=[dict(header='MINI HQ',line=f"24h: {len(recent)} complete",footer=f"{len(issues)} open issues",kind='overview',run_id=None)]
    short={'2001':'Weekly','2002':'Profiles','2003':'Rankings','2004':'Injury Data','2005':'Stories','2006':'Usage','2007':'Defense'}
    for issue in issues:
        number=issue.get('display_number') or 'ISSUE'
        slides.append(dict(header=str(number)+' FAILED',line=short.get(number,issue.get('operation','Review required'))+' · '+issue.get('period','Unknown'),footer='Click for diagnostics',kind='attention',run_id=issue.get('run_id'),operation_id=issue.get('operation_id')))
    for run in recent:
        number=run.get('display_number','—')
        slides.append(dict(header=number+' COMPLETE',line=short.get(number,run['operation'])+' · '+run.get('display_period','Unknown'),footer='Last 24 hours',kind='success',run_id=run['run_id'],operation_id=run.get('operation_id')))
    # Keep rotation order; show only the newest eligible execution per operation.
    unique, positions = [slides[0]], {}
    for candidate in slides[1:]:
        operation_id = candidate.get('operation_id')
        if operation_id is None or operation_id not in positions:
            if operation_id is not None:
                positions[operation_id] = len(unique)
            unique.append(candidate)
        elif (candidate.get('run_id') or 0) > (unique[positions[operation_id]].get('run_id') or 0):
            unique[positions[operation_id]] = candidate
    slides = unique
    slide=slides[page%len(slides)]
    if running:
        run=running[0];number=run.get('display_number','—')
        slide=dict(header=number+' RUNNING',line=short.get(number,run['operation'])+' · '+run.get('display_period','Unknown'),footer=run['elapsed'],kind='running',run_id=run['run_id'])
    return dict(header=slide['header'],line=slide['line'],footer=slide['footer'],kind=slide['kind'],entries=running[:1],
        attention=issues,primary_run_id=slide['run_id'],animate=False,pages=len(slides),page=page%len(slides),
        running_count=len(running),controller_observed=snapshot['scheduler']['observed'],health=snapshot['scheduler']['health'])
