"""Read-only checks used by the existing guarded child process.

Missing authentication adapters report Unknown, never success from CSV timestamps.
No collectors, builders, publishers or regeneration functions are invoked.
"""
import json
from pathlib import Path
if __package__:
    from .department_catalog import reject_pending
else:
    from department_catalog import reject_pending


def inspect_operation(project, operation, season, week, phase, legacy_inspect):
    reject_pending(operation['id'])
    identifier=operation['id']
    probe=operation['inspection']
    result=dict(inspection_complete=True,mode='read_only',operation_id=identifier,season=season,week=week,
                phase=phase,verified=False,publications=[],issues=[],execution_verified=False)
    if probe=='shared_statistics':
        if __package__:
            from .statistics_bridge import inspect_saved
        else:
            from statistics_bridge import inspect_saved
        result.update(inspect_saved(project,identifier,season,week))
    elif probe in ('consensus_rankings','injury_publication','website_publisher'):
        department={'consensus_rankings':'consensus_rankings','injury_publication':'injury_reports','website_publisher':'website_publisher'}[probe]
        result.update(legacy_inspect(project,department,season,week))
        result.update(operation_id=identifier,phase=phase,execution_verified=False)
        if probe=='injury_publication':
            result['publications']=[p for p in result['publications'] if phase is None or p.get('group','').upper()==phase]
            result['verified']=bool(result['publications'])
        if probe=='website_publisher':
            records=result.get('records',[])
            approved=[r for r in records if r['readiness']=='READY']
            catalog=json.loads((project/'den_fantasy_website/content/catalog.json').read_text(encoding='utf-8'))
            rows=[row for row in catalog.get('weeks',[]) if (row.get('season'),row.get('week'))==(season,week)]
            def referenced(item):
                return any(item.get('manifest_path') in row.get('reports',{}).values() or
                    any(snapshot.get('id')==item['id'] and snapshot.get('path')==item.get('manifest_path')
                        for snapshots in row.get('snapshots',{}).values() for snapshot in snapshots) for row in rows)
            synced=[r['id'] for r in approved if r['state']=='ALREADY IMPORTED' and referenced(r)]
            result['website_tracking']=dict(
                producer_authenticated='Verified saved bundles' if approved else 'Unknown / no approved authenticated bundles',
                sync_approved='Approved exact fingerprints' if approved else 'Not approved / Unknown',
                local_synchronized='Verified local content + catalog' if approved and len(synced)==len(approved) else 'Pending / Unknown',
                deployment_requested='Unknown — no request recorded',
                deployment_verified='Unknown — no independent deployment verification',
                approved_ids=[r['id'] for r in approved],synchronized_ids=synced)
    elif probe=='weekly_data':
        from weekly_performance.publication import active_week
        event_week=week-1 if week>1 else None
        result['event_week']=event_week
        if event_week is None:
            result['issues'].append('No completed regular-season week exists before reporting Week 1')
        else:
            state=active_week(project,season,event_week)
            if state:
                folder,bindings,manifest=state
                result['verified']=True
                result['publications']=[dict(authenticated=True,folder=str(folder),event_week=event_week,
                    version=folder.name,published_at=manifest.get('published_at') or manifest.get('generated_at'),
                    publication_policy=manifest.get('publication_policy'))]
            else:
                result['issues'].append('No authenticated completed-game publication for the requested event week')
        result['availability']='Completed-game availability must be established by producer sources before any refresh; no live availability query made.'
    elif probe=='profiles':
        from player_profiles.master_publication import current
        folder,report=current(project)
        manifest=json.loads((folder/'manifest.json').read_bytes())
        provenance=json.loads((folder/'provenance.json').read_bytes())
        capture=json.loads((Path(provenance['source_capture'])/'sources.json').read_bytes())
        result['source_season']=capture.get('season')
        result['verified']=result['source_season']==season
        if not result['verified']:
            result['issues'].append('Authenticated current master belongs to another season; no historical master inferred')
        result['publications']=[dict(authenticated=True,version=folder.name,folder=str(folder),published_at=manifest.get('source_as_of'))]
        result['scope']='Season-wide master; selected report week does not create a profile snapshot.'
        result['validation_summary']=report
    elif probe=='injury_intake':
        from weekly_injury_reports.weekly_intake import load_intake
        from weekly_injury_reports.report_phases import phase_status
        owner=project/'weekly_injury_reports'
        result['phase_status']=phase_status(season,week,root=owner)
        data=load_intake(season,week,root=owner)
        if data:
            result['verified']=True
            result['phase']=data.get('report_phase') or data.get('phase')
            result['publications']=[dict(authenticated=True,version=data['run_id'],
                published_at=data.get('completed_at') or data.get('generated_at') or data.get('retrieved_at'),
                phase=result['phase'])]
            result['issues'].append('Intake authentication does not prove a phase-specific prepared snapshot; phase must match before preparation.')
        else:
            result['issues'].append('No committed authenticated injury intake for this season/report week')
    elif probe=='rankings_sources':
        from weekly_consensus_rankings.weekly_consensus import load_sources
        owner=project/'weekly_consensus_rankings'
        folder=owner/f'data/{season}/week_{week:02d}'
        report=json.loads((folder/'refresh_report.json').read_text(encoding='utf-8'))
        if (report.get('season'),report.get('week'))!=(season,week) or report.get('complete') is not True:
            raise ValueError('Latest source refresh is incomplete or belongs to another period; saved rankings publication is separate')
        if not all(report.get('providers',{}).get(name,{}).get('complete') is True for name in ('FantasyPros','Draft Sharks','Yahoo Fantasy')):
            raise ValueError('Required source providers did not complete')
        # Authoritative parser validates period, completeness, source/identity fields.
        load_sources(folder,season,week,{})
        result['verified']=True
        result['publications']=[dict(authenticated=True,version='validated-saved-source-refresh',folder=str(folder),
            published_at=report.get('retrieved_at'))]
        result['validation_note']='Producer source validation passed; no separate cryptographic refresh receipt is supplied. Not website approval.'
    else:
        directories={
            'prepared':project/f'weekly_injury_reports/data/{season}/week_{week:02d}',
            'afc_west':project/f'data/{season}/weekly_injury_reports/week_{week:02d}',
            'inventory':project/('best_ppr_weekly_team' if operation['option'] in (7,8) else 'team_target_share'),
            'legacy_site':project/'site'}
        folder=directories[probe]
        result['candidate_location']=str(folder)
        result['candidate_exists']=folder.exists()
        result['issues'].append('Unknown: no bounded operation-specific authenticated-output adapter configured. File existence is not verification.')
        if operation['option'] in (4,5):
            from weekly_injury_reports.report_phases import phase_status
            result['phase_status']=phase_status(season,week,root=project/'weekly_injury_reports')
        if probe=='legacy_site':
            result['website_tracking']=dict(producer_authenticated='Unknown',sync_approved='Unknown',
                local_synchronized='Unknown — legacy site/ is separate from den_fantasy_website/',
                deployment_requested='Unknown — no request recorded',deployment_verified='Unknown — no independent verification')
    result['summary']=(f"Verified saved output for option {operation['option']}" if result['verified'] else
                       f"Unknown / unavailable saved output for option {operation['option']}")
    return result
