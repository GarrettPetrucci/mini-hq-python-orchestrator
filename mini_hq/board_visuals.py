"""Read-only Board projection of producer steps in existing parent run logs.

These objects are view models, never persisted runs or executable operations.
"""
from pathlib import Path
import re
from .board_runtime import object_value, duration_label, timestamp
from .department_catalog import PENDING_ID

# Display relationships only. The producer owns automatic execution wiring.
VISUALS = {
    'build_consensus_rankings': ('3001', 'refresh_rankings_sources', '2003'),
    PENDING_ID: ('3002', 'refresh_weekly_data', '2001'),
    'render_afc_west_injuries': ('3003', 'prepare_injury_stories', '2005'),
    'render_all_team_injuries': ('3004', 'prepare_injury_stories', '2005'),
}
VISUAL_NAMES = {'3001':'Consensus Rankings', '3002':'Weekly Fantasy Charts',
                '3003':'AFC West Visuals', '3004':'All-Team Injury Report'}


def visual_timestamp(value, *, date_only=False):
    from .monitoring import parse_time
    from zoneinfo import ZoneInfo
    at=parse_time(value)
    if at is None:return 'Unavailable'
    at=at.astimezone(ZoneInfo('America/New_York'))
    return f'{at:%b} {at.day}, {at.year}' if date_only else f'{at:%b} {at.day}, {at.hour % 12 or 12}:{at:%M %p}'


MARKER = re.compile(r'^\[(?P<number>300[1-4])\] .+ \[(?P<state>RUNNING|OK|FAILED)\]$')
BLOCKED = re.compile(r'^\[(300[1-4])\] BLOCKED: (.+)$')


def recorded_steps(path, log_root):
    """Read full markers, never compacted log excerpts or file modification times."""
    try:
        file=Path(path)
        if not file.is_absolute():file=log_root/file
        file=file.resolve()
        if not file.is_relative_to(log_root.resolve()) or not file.is_file():return {}
        # Oversized/unavailable evidence stays unknown, never a partial success.
        if file.stat().st_size>32*1024*1024:return {}
        steps={};active=None;version_line=False
        with file.open(encoding='utf-8',errors='replace') as stream:
            for line in stream:
                line=line.rstrip('\r\n')
                blocked=BLOCKED.fullmatch(line)
                if blocked:
                    steps[blocked[1]]=dict(state='BLOCKED',reason=blocked[2],started_at=None,ended_at=None,seconds=None)
                    active=None;version_line=False
                    continue
                match=MARKER.fullmatch(line)
                if not match:
                    if active:
                        # Only paths announced inside this visual's own execution.
                        if line.strip()=='Version:':version_line=True;continue
                        if version_line and line.strip():
                            steps[active]['output_paths'].append(line.strip());version_line=False
                        prefix=('Published fresh immutable rankings and synchronized current: ' if active=='3001' else
                                'Published complete projected_ppr_vs_overprojection package: ' if active=='3002' else None)
                        if prefix and line.startswith(prefix):steps[active]['output_paths'].append(line[len(prefix):].strip())
                    continue
                # Installed producer markers carry outcomes, not step timing.
                # Parent start/end/elapsed values are never visual durations.
                number=match['number'];paths=steps.get(number,{}).get('output_paths',[]) if match['state']!='RUNNING' else []
                steps[number]=dict(state=match['state'],started_at=None,ended_at=None,seconds=None,output_paths=paths)
                active=number if match['state']=='RUNNING' else None;version_line=False
        return steps
    except (OSError,TypeError,ValueError):return {}


def pipeline_activity(store,parameters=None):
    """Latest observed marker per operation, on existing manual parent events only."""
    period=" AND json_extract(parameters,'$.season')=? AND json_extract(parameters,'$.week')=?" if parameters else ''
    runs=store.rows("""SELECT * FROM runs WHERE mode='real' AND trigger='manual'
        AND json_extract(parameters,'$.visual_mode') IN ('full','visual')"""+period+' ORDER BY id DESC',
        (parameters['season'],parameters['week']) if parameters else ())
    if not runs:return []
    marks=','.join('?' for _ in runs)
    events=store.rows(f"""SELECT run_id,data FROM (
        SELECT run_id,data,ROW_NUMBER() OVER(PARTITION BY run_id,
            json_extract(data,'$.producer_step.number') ORDER BY id DESC) AS step_order
        FROM events WHERE run_id IN ({marks}) AND json_extract(data,'$.producer_step') IS NOT NULL
        ) WHERE step_order=1""",tuple(run['id'] for run in runs))
    steps={run['id']:{} for run in runs}
    for event in events:
        step=object_value(object_value(event['data']).get('producer_step'))
        if step.get('number'):steps[event['run_id']][step['number']]=step
    return [(run,steps[run['id']]) for run in runs]


def step_runtime(step,parent,now,observed):
    """Elapsed observed stdout interval, never the containing pipeline duration."""
    start=timestamp(step.get('started_at'));end=timestamp(step.get('finished_at'))
    if start is None or start>now:return None,False
    if step['state']=='RUNNING':
        if parent['state']!='RUNNING' or parent.get('ended_at') or not observed or end:return None,False
        return (now-start).total_seconds(),True
    if step['state'] in ('OK','FAILED') and end is not None and start<=end<=now:
        return (end-start).total_seconds(),False
    return None,False


def project_pipeline_data(rows,activity,operations,app,now,observed):
    """Transient Board activity; the installed final accounting remains sole writer."""
    from .department_catalog import display_number
    from .monitoring import run_presentation
    from .periods import resolve
    from .board_presenter import board_timestamp,board_calendar_week,MINT,CORAL,BLUE,MUTED
    registry={display_number(op):op for op in operations}
    projected=set()
    for parent,steps in activity:
        if parent['state']!='RUNNING' or parent.get('ended_at'):continue
        for number,step in steps.items():
            if number not in ('2001','2003','2004','2005') or number in projected:continue
            op=registry[number];row=next(r for r in rows if r['operation_id']==op['id'])
            actual=row.get('latest_execution')
            if actual and object_value(actual['parameters']).get('manual_pipeline_run_id')==parent['id']:continue
            projected.add(number)
            seconds,live=step_runtime(step,parent,now,observed)
            state={'RUNNING':'RUNNING','OK':'SUCCESS','FAILED':'FAILED'}.get(step['state'])
            if state is None:continue
            params={key:step.get(key) for key in ('season','week','phase')}
            params['resolved_period']=resolve(op,params)
            run=dict(parent,operation_id=op['id'],parameters=params,state=state,
                started_at=step['started_at'],ended_at=step.get('finished_at'),progress=None,
                result=dict(launcher='subprocess',producer_step_state=step['state'],exit_code=None,
                    execution_state='completed' if state=='SUCCESS' else 'running' if state=='RUNNING' else 'failed',
                    execution=dict(elapsed_seconds=seconds)))
            view=run_presentation(run,operations,app,now,observed)
            view.update(stage=step['stage'],percent=None,elapsed_seconds=seconds,elapsed=duration_label(seconds),
                        pipeline_parent_run_id=parent['id'])
            row['current']=view if state=='RUNNING' else None
            row['active']=([view] if state=='RUNNING' else [])
            row['live_pipeline_step']=view
            status={'RUNNING':'Running' if observed else 'Running (unconfirmed)','SUCCESS':'Completed','FAILED':'Failed'}[state]
            tag={'RUNNING':'active' if observed else 'neutral','SUCCESS':'verified','FAILED':'failed'}[state]
            if state=='RUNNING':status+='\n'+step['stage'][:55]
            table=row['table']
            table.update(status=status,tag=tag,color={'active':BLUE,'neutral':MUTED,'verified':MINT,'failed':CORAL}[tag],
                last_ran=board_timestamp(step['started_at'])+'\nReporting Week '+str(step['week']),last_sort=step['started_at'],
                previous_run_time_seconds=table.get('run_time_seconds'),run_time_seconds=seconds,runtime_live=live)


def visual_records(store,activity=None,parameters=None):
    """Reuse final results or the existing child-start event while a run is active."""
    parents=tuple(dict.fromkeys([value[1] for value in VISUALS.values()]+list(VISUALS)))
    marks=','.join('?' for _ in parents)
    period=" AND json_extract(parameters,'$.season')=? AND json_extract(parameters,'$.week')=?" if parameters else ''
    values=parents+((parameters['season'],parameters['week']) if parameters else ())
    runs=store.rows(f"SELECT * FROM runs WHERE mode='real' AND operation_id IN ({marks})"+period+' ORDER BY id DESC',values)
    result={identifier:[] for identifier in VISUALS}
    live={run['id']:steps for run,steps in (pipeline_activity(store) if activity is None else activity)}
    root=Path(store.directory)/'logs'
    for run in runs:
        if object_value(run.get('parameters')).get('manual_pipeline_run_id'):continue
        evidence=object_value(run.get('result'))
        execution=object_value(evidence.get('execution'))
        if not execution.get('stdout_path'):
            for event in store.rows('SELECT data FROM events WHERE run_id=? ORDER BY id DESC',(run['id'],)):
                data=object_value(event['data'])
                if data.get('stdout_path'):execution=data;break
        path=execution.get('stdout_path')
        steps=recorded_steps(path,root) if path else {}
        for number,step in live.get(run['id'],{}).items():
            if number.startswith('300'):
                steps[number]=dict(steps.get(number,{}),**step,seconds=None,ended_at=step.get('finished_at'))
        params=object_value(run.get('parameters'))
        if params.get('visual_mode') and run['operation_id'] in VISUALS:
            number=VISUALS[run['operation_id']][0]
            # This is an explicitly requested visual, so its own child interval
            # measures the selected execution (including Full Pipeline stages).
            # Historical automatic visuals still require their own marker evidence.
            state={'SUCCESS':'OK','FAILED':'FAILED','INTERRUPTED':'UNKNOWN'}.get(run['state'],run['state'])
            observed=list(live.get(run['id'],{}).values())
            active=next((s for s in observed if s['state']=='RUNNING'),None)
            own=dict(steps.get(number,{}),state=state,started_at=run.get('started_at'),
                finished_at=run.get('ended_at'),ended_at=run.get('ended_at'),
                seconds=None,
                requested=True,stage=(active or {}).get('stage') or run.get('message'),parent_run=run,number=number,
                upstream=number)
            result[run['operation_id']].append(own)
            steps.pop(number,None)
        for identifier,(number,parent,upstream) in VISUALS.items():
            if (run['operation_id']!=parent and not object_value(run.get('parameters')).get('visual_mode')) or number not in steps:continue
            step=dict(steps[number],parent_run=run,number=number,upstream=upstream)
            if step['state']=='RUNNING' and (run['state']!='RUNNING' or run.get('ended_at')):
                step['state']='UNKNOWN';step['seconds']=None
            result[identifier].append(step)
    return result


def visual_view(record, operation, operations, app, now, observed):
    from .monitoring import run_presentation
    from .board_presenter import board_calendar_week
    parent=record['parent_run'];view=run_presentation(parent,operations,app,now,observed)
    state=record['state']
    if record.get('requested'):
        from .board_runtime import execution_duration
        seconds,live=execution_duration(parent,[],now,observed)
        view.update(operation=VISUAL_NAMES[record['number']],display_number=record['number'],
            state={'OK':'Completed','FAILED':'Failed','RUNNING':'Running' if observed else 'Running (unconfirmed)'}.get(state,view['state']),
            elapsed_seconds=seconds,elapsed=duration_label(seconds),percent=None,stage=record.get('stage') or view['stage'],
            producer_step=False,parent_context_at=parent.get('started_at'),
            run_date=visual_timestamp(parent.get('started_at'),date_only=True),
            last_ran_label=visual_timestamp(parent.get('started_at'))+' - Reporting Week '+str(object_value(parent['parameters']).get('week')))
        return view
    if record.get('started_at'):
        record=dict(record,seconds=step_runtime(record,parent,now,observed)[0])
    label={'OK':'Completed','FAILED':'Failed','BLOCKED':'Blocked',
           'RUNNING':'Running' if observed else 'Running (unconfirmed)'}.get(state,'Unknown')
    view.update(operation_id=operation['id'],operation=VISUAL_NAMES[record['number']],option=operation.get('option'),
        display_number=record['number'],presentation_department='3000',label=record['number']+' '+operation['name'],
        state=label,request_state={'OK':'SUCCESS','FAILED':'FAILED','RUNNING':'RUNNING'}.get(state,state),
        verified=False,verification='Producer step marker; no Mini HQ output validation',
        stage=record.get('stage') or f"{record['number']} within parent {record['upstream']} run #{parent['id']}; parent logs shown below. "+
            (record.get('reason') or ('Step start/end timestamps unavailable.' if not record['started_at'] else 'Recorded step timestamps.')),
        error=record.get('reason') if state=='BLOCKED' else 'Producer step failed; see parent logs' if state=='FAILED' else None,
        elapsed_seconds=record['seconds'],elapsed=duration_label(record['seconds']),percent=None,
        started_at=record['started_at'],ended_at=record['ended_at'],trigger='dependency',
        employee='Unassigned',recorded_worker='Not recorded',employee_activity='Not observed working',
        completed_game_week=view['completed_game_week'] if record['number']=='3002' else None,
        producer_step=True,parent_context_at=parent.get('started_at') or parent.get('created_at'),
        run_date=visual_timestamp(record.get('started_at') or parent.get('started_at'),date_only=True),
        last_ran_label=visual_timestamp(record.get('started_at') or parent.get('started_at'))+' - Reporting Week '+str(object_value(parent['parameters']).get('week')))
    params=object_value(parent.get('parameters'))
    if record['number']=='3002' and params.get('visual_mode')=='full':
        # Use recorded producer context, including historical pre-correction runs.
        weekly=next((step for step in object_value(parent.get('result')).get('producer_steps',[])
                     if step.get('number')=='2001'),{})
        report=record.get('week') or weekly.get('week') or params['week']
        view.update(reporting_week=report,completed_game_week=report-1,execution_week=report-1,
                    period=f"{params['season']} · reporting Week {report} · completed game Week {report-1}",
                    display_period=f"{params['season']} · completed game Week {report-1}")
    return view


def project_visuals(store, rows, operations, app, scheduler, now,activity=None,parameters=None):
    from .department_catalog import board_operations
    from .board_presenter import board_calendar_week, MINT, CORAL, BLUE, MUTED
    records=visual_records(store,activity,parameters)
    for op in board_operations(operations):
        identifier=op['id']
        if identifier not in VISUALS:continue
        number,parent,upstream=VISUALS[identifier]
        row=next((r for r in rows if r['operation_id']==identifier),None)
        if row is None:
            row=dict(operation_id=identifier,employee='Unassigned');rows.append(row)
        row.update(display_name=VISUAL_NAMES[number],visual_records=records[identifier],capability='Manual visual; no independent schedule',next_reason='Not scheduled',run_count=len(records[identifier]))
        pair=[r for r in records[identifier] if (r['started_at'] or not r.get('requested')) and r['state'] not in ('BLOCKED','MISSING')][:2]
        for record in pair:
            if record.get('requested'):
                from .board_runtime import execution_duration
                record['seconds']=execution_duration(record['parent_run'],[],now,scheduler['observed'])[0]
            elif record.get('started_at'):record['seconds']=step_runtime(record,record['parent_run'],now,scheduler['observed'])[0]
        latest=next((r for r in records[identifier] if r['state']!='MISSING'),None)
        status={'OK':'Completed','FAILED':'Failed','BLOCKED':'Blocked','QUEUED':'Queued','RUNNING':'Running' if scheduler['observed'] else 'Running (unconfirmed)'}.get(latest['state'] if latest else None,'Unknown')
        tag={'Completed':'verified','Failed':'failed','Running':'active'}.get(status,'neutral')
        attempt=pair[0] if pair else None
        at=(attempt['started_at'] or attempt['parent_run']['started_at']) if attempt else None
        last=(visual_timestamp(at)+'\nReporting Week '+str(object_value(attempt['parent_run']['parameters']).get('week'))) if at else 'No runs for selected reporting week'
        row['technical_next']='Not scheduled'
        row['table']=dict(last_ran=last,last_sort=at or '',next_run='Not scheduled',next_sort='',status=status,tag=tag,
            color={'verified':MINT,'failed':CORAL,'active':BLUE,'neutral':MUTED}[tag],
            run_time_seconds=attempt['seconds'] if attempt else None,
            previous_run_time_seconds=pair[1]['seconds'] if len(pair)>1 else None,
            runtime_live=bool(attempt and attempt['state']=='RUNNING' and scheduler['observed'] and attempt['seconds'] is not None))
        row['current']=None
        if latest and latest['state']=='RUNNING':
            view=visual_view(latest,op,operations,app,now,scheduler['observed'])
            row['current']=view
            if latest.get('stage'):row['table']['status']+='\n'+latest['stage'][:55]
    return records


def selected_visual(store, row, operation, request, operations, app, scheduler, now):
    from .monitoring import run_details
    records=row['visual_records'];before=request.get('history_before')
    page=[r for r in records if before is None or r['parent_run']['id']<before]
    views=[dict(visual_view(r,operation,operations,app,now,scheduler['observed']),output_folder=output_folder(r,app)) for r in page[:50]]
    history=dict(runs=views,has_older=len(page)>50,before=before,include_legacy=False)
    run_id=request.get('run_id')
    record=next((r for r in records if r['parent_run']['id']==run_id),None) if run_id is not None else page[0] if page else None
    detail=None
    if record:
        detail=run_details(store,record['parent_run']['id'],operations,app,now)
        detail['view']=visual_view(record,operation,operations,app,now,scheduler['observed'])
        detail['view']['next_run_label']=row['table']['next_run'].replace('\n',' - ')
        detail['technical_context']=dict(parent_run=detail['run'],upstream=record['upstream'],visual_step=record['number'],
            timing=('Selected execution uses its recorded child start and elapsed time.' if record.get('requested') else 'Timing observes this visual\'s stdout markers, not producer-native timestamps.' if record.get('started_at') else
                    'Last Ran is the containing execution start; individual visual timing is not recorded.'),
            next_trigger=row['technical_next'],recorded_output_paths=record.get('output_paths',[]),output_folder=output_folder(record,app))
        # Keep diagnostics tied to the actual parent process. The Summary must not
        # present its exit code/runtime as the visual's execution result.
        if record.get('requested'):return dict(operation=operation,row=row,history=history,run_detail=detail)
        parent_code=detail['diagnostics']['exit_code']
        detail['diagnostics']=dict(detail['diagnostics'],exit_code=None,
            error=detail['view']['error'] or 'No visual step error recorded',
            stdout=f"PARENT {record['upstream']} RUN #{record['parent_run']['id']} (process exit code: {parent_code}); includes visual step output.\n"+detail['diagnostics']['stdout'])
        detail['run']=dict(detail['run'],result=dict(producer_step=record['state'],parent_run_id=record['parent_run']['id']))
        detail['summary']=dict(last_attempt=None,last_verified_execution=None,freshness='Unknown',evidence=None,evidence_checked_at=None)
    return dict(operation=operation,row=row,history=history,run_detail=detail)


def output_folder(record, app):
    """Locate a retained folder, never authenticate, publish, or follow current/latest."""
    from .monitoring import parse_time
    project=Path(app['source_project']).resolve();number=record['number']
    dataset={'3001':'weekly_consensus_rankings','3002':'weekly_fantasy_charts',
             '3003':'weekly_injury_reports','3004':'weekly_injury_reports'}[number]
    parent=record['parent_run'];start=parse_time(parent.get('started_at'));end=parse_time(parent.get('ended_at'))
    found=set()
    for raw in record.get('output_paths',[]):
        try:
            path=Path(raw)
            if not path.is_absolute():continue
            folder=path.parent if path.suffix.lower() in ('.html','.csv') else path
            relative=folder.resolve().relative_to(project/'data')
            parts=relative.parts
            if len(parts)<4 or parts[1]!=dataset:continue
            # Never navigate to a shared all-team folder for the scoped AFC operation.
            if number=='3003' and 'afc_west' not in parts:continue
            versions=[i for i,part in enumerate(parts) if re.fullmatch(r'v[0-9]{3,}',part)]
            if versions:
                if folder.is_dir():found.add(str(folder.resolve()))
                continue
            if folder.name!='current' or start is None or end is None:continue
            # Existing per-version metadata identifies a version made during this run.
            # No hashes, receipts, inputs, or producer validation APIs are consulted.
            public=folder.parent
            suffix=Path(parts[0],*parts[2:-1])
            private=project/dataset/'_internal/publications'/suffix
            for manifest in private.glob('v[0-9]*/render_manifest.json'):
                metadata=object_value(manifest.read_text(encoding='utf-8'))
                at=parse_time(metadata.get('published_at'))
                version=manifest.parent.name
                if at and start<=at<=end and re.fullmatch(r'v[0-9]{3,}',version) and (public/version).is_dir():
                    retained=(public/version).resolve()
                    if retained.is_relative_to(project/'data'):found.add(str(retained))
        except (OSError,ValueError,TypeError):continue
    return next(iter(found)) if len(found)==1 else None
