"""Schedule decisions only. Data quality and publication belong to the producer."""
from datetime import datetime, time, timedelta, timezone
import json
from .periods import EASTERN, calendar_for, resolve, season_start

WEEKLY = 'refresh_weekly_data'
PROFILES = 'refresh_player_profiles'
RANKINGS = 'refresh_rankings_sources'
INTAKE = 'refresh_injury_data'
STORIES = 'prepare_injury_stories'
OPERATIONS = (PROFILES, RANKINGS, INTAKE, STORIES)
STATISTICS = 'refresh_player_usage'
STATISTICS_PEER = 'refresh_defense_vs_position'
STATISTICS_GROUP = (STATISTICS, STATISTICS_PEER)
SUPPORTED = (WEEKLY, *OPERATIONS, *STATISTICS_GROUP)
POLICIES = {
    WEEKLY: dict(days=(1,), at='09:00'),
    PROFILES: dict(days=(2,5), at='09:00', deadline='23:59'),
    RANKINGS: dict(days=(1,), at='14:30', deadline='18:30'),
    INTAKE: dict(days=(2,5), at='20:30', deadline='23:30'),
    STORIES: dict(dependency=INTAKE, max_age_hours=6),
    STATISTICS: dict(dependency=WEEKLY, retry_minutes=15),
    STATISTICS_PEER: dict(dependency=WEEKLY, retry_minutes=15),
}


def setting(identifier):
    if identifier in STATISTICS_GROUP:identifier=STATISTICS  # One group switch, never two publishers.
    return 'option1_automation_enabled' if identifier==WEEKLY else 'data_automation_'+identifier


def authorized(store, operation):
    return (operation['id'] in SUPPORTED and operation.get('production_enabled') is True
            and store.setting(setting(operation['id']), False) is True)


def slot_key(parameters):
    return 'operation:'+datetime.fromisoformat(parameters['occurrence']).astimezone(timezone.utc).isoformat()


def occurrences(identifier, app, now):
    if now.tzinfo is None:
        raise ValueError('Aware scheduler clock required')
    if identifier in (STORIES,*STATISTICS_GROUP):
        return []
    calendar = calendar_for(app['source_project'])
    period = resolve(dict(period_semantics='report'), {}, calendar=calendar, now=now, selection='automatic')
    season, week = period['season'], period['reporting_week']
    local = now.astimezone(EASTERN)
    if identifier==WEEKLY:
        result=[]
        for report in range(2,week+1):
            day=season_start(calendar,season)+timedelta(weeks=report-1,days=1)
            slot=datetime.combine(day,time(9),EASTERN)
            if slot<=now:
                result.append(dict(season=season,week=report,phase=None,occurrence=slot.isoformat()))
        return result
    config=POLICIES[identifier]
    if identifier==RANKINGS:
        monday=season_start(calendar,season)+timedelta(weeks=week-1)
        slot=datetime.combine(monday+timedelta(days=1),time(14,30),EASTERN)
        if local.weekday()==1:
            end=slot.replace(hour=18,minute=30)
        elif local.weekday() in (2,3,4):
            if local.weekday()==2 and local.time()<time(9):
                return []
            end=(slot.astimezone(timezone.utc)+timedelta(hours=72)).astimezone(EASTERN)
            if now>=end:
                return []
        else:
            return []
    else:
        if local.weekday() not in config['days']:
            return []
        slot=datetime.combine(local.date(),time.fromisoformat(config['at']),EASTERN)
        end=datetime.combine(local.date(),time.fromisoformat(config['deadline']),EASTERN)
    if not slot<=now<=end:
        return []
    phase=('WEDNESDAY' if local.weekday()==2 else 'SATURDAY') if identifier==INTAKE else None
    return [dict(season=season,week=week,phase=phase,occurrence=slot.isoformat(),deadline=end.isoformat())]


def legacy_consumed(store, identifier, params):
    """Preserve old attempts/cursors without rewriting historical rows or evidence."""
    for row in store.rows("SELECT * FROM runs WHERE operation_id=? AND mode='real' ORDER BY id DESC", (identifier,)):
        old=json.loads(row['parameters']);result=json.loads(row.get('result') or '{}')
        if row['trigger']=='manual' and old.get('manual_run') is True:
            continue  # Explicit runs never consume a scheduled occurrence.
        if (old.get('season'),old.get('week')) != (params['season'],params['week']):
            continue
        occurrence=old.get('occurrence')
        if occurrence and datetime.fromisoformat(occurrence)==datetime.fromisoformat(params['occurrence']):
            if not (result.get('deferred') is True and result.get('writer_started') is False):
                return row['id']
        if identifier==WEEKLY and row['state'] in ('SUCCESS','FAILED','RUNNING','QUEUED'):
            return row['id']
    contexts=['data:'+params['occurrence']]
    if identifier==WEEKLY:
        contexts.append(f"{params['season']}:{params['week']}")
    for context in contexts:
        rows=store.rows('SELECT decision FROM reconciliation WHERE operation_id=? AND context=?',(identifier,context))
        if rows:
            decision=json.loads(rows[0]['decision'])
            if decision.get('held') or decision.get('done') or decision.get('authenticated_saved_output'):
                return 0  # Consumed without inventing a real execution Run ID.
    return None


def presentation(store, operation, app, scheduler, now):
    identifier=operation['id'];enabled=identifier!=STORIES and authorized(store,operation)
    result=dict(scheduler,enabled=enabled,next_eligibility=None,dependency_label=None)
    result['next_label']='Disabled' if not enabled else 'Next eligible occurrence unavailable'
    if identifier in STATISTICS_GROUP:
        return dict(result,next_label='After successful 2001; shared refresh and catch-up' if enabled else 'Disabled',
                    dependency_label='2001; one coordinated 2006/2007 publication')
    if identifier==STORIES:
        return dict(result,next_label='Not scheduled')
    if not enabled:
        return result
    local=now.astimezone(EASTERN);config=POLICIES[identifier]
    try:
        due=occurrences(identifier,app,now)
        if due:
            result['next_label']='Eligible occurrence; waits for available writer'
        for offset in range(8):
            day=local.date()+timedelta(days=offset)
            slot=datetime.combine(day,time.fromisoformat(config['at']),EASTERN)
            if day.weekday() in config['days'] and slot>now:
                resolve(dict(period_semantics='report'),{},calendar=calendar_for(app['source_project']),now=slot,selection='automatic')
                result.update(next_eligibility=slot.isoformat(),next_label='Next scheduled occurrence')
                break
    except (ValueError,OSError,KeyError):
        result['next_label']='Calendar eligibility unavailable'
    return result
