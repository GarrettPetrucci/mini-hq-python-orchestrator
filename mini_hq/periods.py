"""Explicit producer period semantics and calendar-driven automatic resolution."""
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo('America/New_York')


def calendar_for(project):
    return json.loads((Path(project)/'weekly_injury_reports/data/report_calendar.json').read_text(encoding='utf-8'))


def season_start(calendar, season):
    try:
        start = date.fromisoformat(calendar[str(season)]['week_01_monday'])
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError(f'Configure the producer report calendar for NFL season {season}') from exc
    if start.weekday() != 0:
        raise ValueError('Producer week_01_monday must be a Monday')
    return start


def weekly_slot(calendar, season, reporting_week):
    day = season_start(calendar, season) + timedelta(weeks=reporting_week-1, days=1)
    return datetime.combine(day, time(9), EASTERN)


def resolve(operation, parameters, *, calendar=None, now=None, selection='manual'):
    if selection not in ('manual', 'automatic'):
        raise ValueError('Period selection must be manual or automatic')
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('Timezone-aware clock required')
    if selection == 'automatic':
        if not calendar:
            raise ValueError('Automatic periods require the producer season calendar')
        # January belongs to the season whose explicit calendar covers it.
        candidates = [(season_start(calendar, int(s)), int(s)) for s in calendar]
        candidates = [(d, s) for d, s in candidates if d <= now.astimezone(EASTERN).date()]
        if not candidates:
            raise ValueError('No configured NFL season has started')
        start, season = max(candidates)
        report = (now.astimezone(EASTERN).date()-start).days//7+1
        if report > 18:
            raise ValueError('Season boundary: completed Week 18 requires reporting Week 19, outside the audited main.py menu contract; reconcile explicitly')
        parameters = dict(season=season, week=report)
    season, report = int(parameters['season']), int(parameters['week'])
    if not 2000 <= season <= 2100 or not 1 <= report <= 18:
        raise ValueError('Season must be 2000–2100; reporting week must be 1–18')
    event = report-1 if report > 1 else None
    semantics = operation['period_semantics']
    actual = None if semantics == 'season' else event if semantics == 'completed' else (event or 1) if semantics == 'completed_legacy' else report
    result = dict(season=season, reporting_week=report, completed_game_week=event,
                  execution_week=actual, selection=selection, resolved_at=now.isoformat(),
                  eligible=True, reason='Producer source availability must also pass')
    if semantics == 'completed' and event is None:
        result.update(eligible=False, reason='Week 1 has no prior completed regular-season game week')
    elif semantics == 'completed' and calendar is not None:
        slot = weekly_slot(calendar, season, report)
        result['eligible_at'] = slot.isoformat()
        if now < slot:
            result.update(eligible=False, reason='Completed-week eligibility begins Tuesday at 09:00 America/New_York; final source results are also required')
    return result


def next_tuesday(now):
    local = now.astimezone(EASTERN)
    day = local.date()+timedelta(days=(1-local.weekday()) % 7)
    slot = datetime.combine(day, time(9), EASTERN)
    if slot <= now:
        slot = datetime.combine(day+timedelta(days=7), time(9), EASTERN)
    return slot


def update_display_period(app, now=None):
    """Display context only; scheduling continues resolving its own occurrences."""
    if app.get('display_period_mode','automatic')=='manual':
        app['display_period_error']=None
        return False
    try:
        current=resolve(dict(period_semantics='report'),{},calendar=calendar_for(app['source_project']),
                        now=now,selection='automatic')
    except (ValueError,OSError,KeyError,TypeError) as exc:
        app['display_period_error']=str(exc)
        return False
    changed=(app.get('season'),app.get('week'))!=(current['season'],current['reporting_week'])
    app.update(season=current['season'],week=current['reporting_week'],display_period_error=None)
    return changed
