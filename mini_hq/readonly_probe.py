"""Isolated child: allow only reading source, no network/processes/filesystem writes.

This guard is defense in depth for audited local Python code, not an OS sandbox
for hostile native extensions. Never import collectors or refresh/build entrypoints.
"""
import sys
sys.dont_write_bytecode = True
import os
import json
from pathlib import Path
from datetime import datetime, timezone


def read_only_guard(event, args):
    if event == 'open':
        mode = args[1]
        flags = args[2] or 0
        if (isinstance(mode, str) and any(c in mode for c in 'wax+')) or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            raise PermissionError('Read-only inspector blocked a file write')
    if event in {'os.remove', 'os.rename', 'os.rmdir', 'os.mkdir', 'os.chmod', 'os.utime',
                 'os.link', 'os.symlink', 'shutil.copyfile', 'subprocess.Popen', 'os.system',
                 'os.startfile', 'os.truncate', 'os.putenv'} or event.startswith(('socket.', 'winreg.')):
        raise PermissionError('Read-only inspector blocked: ' + event)


def inspect(project, workflow, season, week, phase=None):
    # Also protect direct child invocation before imports or filesystem inspection.
    if workflow in ('3002', 'catalog:3002', 'generate_weekly_fantasy_charts'):
        raise PermissionError('3002 is pending; inspection is unavailable')
    project = Path(project).resolve()
    sys.path.insert(0, str(project))
    sys.path.insert(0, str(project/'den_fantasy_website/tools'))
    sys.addaudithook(read_only_guard)
    local = Path(__file__).resolve().parent
    operations=json.loads((local.parent/'config/operations.json').read_text(encoding='utf-8'))
    operation=next((op for op in operations if op['id']==workflow),None)
    if workflow in ('weekly_data','best_team','target_share'):
        operation=next(op for op in operations if op['department']==workflow)
    if operation:
        sys.path.insert(0,str(local))
        from operation_probe import inspect_operation
        try:
            result=inspect_operation(project,operation,season,week,phase,inspect)
        except (ValueError,OSError,KeyError,TypeError) as exc:
            result=dict(inspection_complete=True,mode='read_only',operation_id=operation['id'],season=season,week=week,
                        phase=phase,verified=False,execution_verified=False,publications=[],issues=[str(exc)],summary='No verified output: '+str(exc))
        result['inspected_at']=datetime.now(timezone.utc).isoformat()
        return result
    result = dict(inspection_complete=True, mode='read_only', workflow=workflow,
                  season=season, week=week, verified=False, publications=[], issues=[],
                  inspected_at=datetime.now(timezone.utc).isoformat())
    if workflow == 'consensus_rankings':
        from weekly_consensus_rankings import public_library as library
        owner = project/'weekly_consensus_rankings'
        result['available_periods'] = [str(p.relative_to(owner/'_internal/publications'))
                                       for p in sorted((owner/'_internal/publications').glob('*/week_*/current.json'))]
        try:
            state = library.active(season, week, owner=owner)
            manifest = state['manifest']
            result['publications'].append(dict(version=state['version'], folder=str(state['folder']),
                published_at=manifest.get('published_at'), authenticated=True))
            result['verified'] = True
        except (ValueError, OSError, KeyError) as exc:
            result['issues'].append(str(exc))
        result['source_readiness'] = 'Collectors not executed; publication authentication does not prove current provider freshness.'
        result['approval_note'] = 'Authenticated output is not public-publishing approval; Revision 8 is not automatically approved.'
    elif workflow == 'injury_reports':
        from weekly_injury_reports import public_library as library
        from weekly_injury_reports.report_phases import phase_status
        owner = project/'weekly_injury_reports'
        result['available_periods'] = [str(p.relative_to(owner/'_internal/publications'))
                                       for p in sorted((owner/'_internal/publications').glob('*/week_*/*/current.json'))]
        try:
            result['phase_status'] = phase_status(season, week, root=owner)
            if result['phase_status']['report_phase'] is None:
                result['historical_availability'] = ('Historical reconstruction was not evaluated. It can scan large frozen input trees. '
                    'Authenticated published phases below remain readable; a future historical render must call '
                    'historical_reports.historical_availability and resolve_historical before execution.')
        except (ValueError, OSError, KeyError) as exc:
            result['issues'].append(str(exc))
        for group in ('wednesday', 'saturday', 'legacy'):
            try:
                state = library.active(owner, season, week, group)
                result['publications'].append(dict(group=group, version=state['version'],
                    folder=str(state['folder']), authenticated=True, metadata=state['metadata']))
            except (ValueError, OSError, KeyError) as exc:
                result['issues'].append(group + ': ' + str(exc))
        result['verified'] = bool(result['publications'])
    elif workflow == 'website_publisher':
        from website_sync import core
        site = project/'den_fantasy_website'
        registry = json.loads((site/'config/report_sources.json').read_text(encoding='utf-8'))
        # Discover inventory across weeks, authenticate only the requested period.
        inventory = core.discover(project, registry)
        only = [i['id'] for i in inventory if (i['season'], i['week']) == (season, week)]
        records = core.safe_summary(core.inspect(project, site, registry, only=only)) if only else []
        result['records'] = records
        result['available_periods'] = sorted({f"{i['season']}/week_{i['week']:02d}" for i in inventory})
        result['verified'] = any(i['readiness'] == 'READY' for i in records)
        result['publications'] = [dict(id=i['id'], version=i['version'], fingerprint=i.get('fingerprint'),
                                       state=i['state'], authenticated=True)
                                  for i in records if i['readiness'] == 'READY']
        result['missing_dependencies'] = []
        if not any(i['kind'] == 'rankings' and i['readiness'] == 'READY' for i in records):
            result['missing_dependencies'].append(dict(workflow='consensus_rankings', season=season, week=week,
                requirement='Authenticated rankings with matching website approval fingerprint; production request remains disabled'))
        result['changed_sources'] = [i['id'] for i in records if i['readiness'] == 'READY' and i['state'] == 'NEW']
        result['issues'] = [i['id'] + ': ' + '; '.join(i['diagnostics']) for i in records if i['readiness'] != 'READY']
        if not records:
            result['issues'].append('No saved source candidates for this period')
        result['deployment'] = 'Local synchronization only. Git push and public deployment need separate explicit approval; live deployment not verified.'
    else:
        raise ValueError('Unknown workflow')
    result['summary'] = (f"{len(result['publications'])} authenticated output(s) for {season} Week {week}"
                         if result['verified'] else f'No verified output for {season} Week {week}')
    return result


if __name__ == '__main__':
    try:
        project, workflow, season, week = sys.argv[1:5]
        phase=sys.argv[5] if len(sys.argv)>5 else None
        if phase not in (None,'WEDNESDAY','SATURDAY'):
            raise ValueError('Invalid phase')
        season, week = int(season), int(week)
        if not 2000 <= season <= 2100 or not 1 <= week <= 18:
            raise ValueError('Invalid inspection period')
        print(json.dumps(inspect(project, workflow, season, week,phase), default=str))
    except Exception as exc:
        print(f'{type(exc).__name__}: {exc}', file=sys.stderr)
        raise SystemExit(1)
