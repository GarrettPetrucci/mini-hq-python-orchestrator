"""Eastern scheduling policy and calendar-derived Option 1 reconciliation plans.

The controller dispatches work; these functions never invoke a producer or approve
publication. Only the separately persisted Option 1 authorization can enable it.
"""
from datetime import datetime,timedelta,timezone,time
from zoneinfo import ZoneInfo

EASTERN=ZoneInfo('America/New_York')
POLICIES={
    1:dict(kind='weekly',at='09:00',weekday=1,catch_up=True,
           gate='producer_final_games_and_verified_publication'),
    2:dict(kind='freshness',hours=24,catch_up=True,gate='authenticated_profile_age'),
    3:dict(kind='daily',at='20:30',catch_up=True,gate='authoritative_injury_phase'),
    4:dict(kind='dependency',predecessors=[3],catch_up=False,gate='phase_bound_authenticated_intake_needs_stories',resource='ollama',retry=False),
    5:dict(kind='dependency',predecessors=[4],catch_up=False,gate='authenticated_preparation_and_phase_or_history'),
    6:dict(kind='dependency',predecessors=[4],catch_up=False,gate='authenticated_preparation_and_phase_or_history'),
    11:dict(kind='daily',at='13:00',catch_up=False,gate='active_fantasy_week'),
    12:dict(kind='dependency',predecessors=[11],catch_up=False,gate='authenticated_refresh_requires_build'),
    14:dict(kind='approved_content',catch_up=False,gate='fingerprint_pinned_approval_and_authenticated_prerequisites'),
}


def daily_slot(now,at):
    if now.tzinfo is None:
        raise ValueError('Timezone-aware time required')
    hour,minute=map(int,at.split(':'))
    date=now.astimezone(EASTERN).date()
    slot=datetime.combine(date,time(hour,minute),EASTERN)
    if slot>now:
        slot=datetime.combine(date-timedelta(days=1),time(hour,minute),EASTERN)
    return slot.astimezone(timezone.utc)


def evaluate(option,now,last=None,*,eligible=False,overdue=False,production_enabled=False):
    policy=POLICIES.get(option)
    if not policy:
        return dict(decision='inactive',reason='No automatic policy for this operation')
    slot=daily_slot(now,policy['at']) if policy['kind']=='daily' else None
    due=overdue or (slot is not None and (last is None or last<slot))
    if not production_enabled:
        return dict(decision='locked',due=due,slot=slot.isoformat() if slot else None,
                    reason='Phase 3A production lock; gate: '+policy['gate'])
    # Even future callers must supply authoritative eligibility independently of
    # overdue status. This function never infers it from file existence/exit code.
    if not due or not eligible:
        return dict(decision='ineligible',due=due,reason=policy['gate'])
    return dict(decision='eligible_catch_up' if policy['catch_up'] else 'review',due=due,
                slot=slot.isoformat() if slot else None)


def reconcile(store,operations,app,now=None):
    now=now or datetime.now(timezone.utc)
    context=f"{app['season']}:{app['week']}"
    for op in operations.values():
        result=evaluate(op['option'],now)
        import json
        store.execute('INSERT OR REPLACE INTO reconciliation VALUES(?,?,?,?)',
            (op['id'],context,json.dumps(result),now.isoformat()))
    # One durable decision per operation/context, not one request per missed slot.


def weekly_plan(app, now, *, enabled=False):
    """All distinct eligible weeks, latest first; no replay of clock windows.

    Reconcile each authenticated publication before deciding which missing week
    to submit. Manual Settings are intentionally absent from this calculation.
    """
    from .periods import calendar_for, resolve
    from .weekly import UNATTENDED_ENABLED
    try:
        calendar=calendar_for(app['source_project'])
        current=resolve(dict(period_semantics='completed'), {}, calendar=calendar, now=now, selection='automatic')
        periods=[]
        for report in range(current['reporting_week'],1,-1):
            period=resolve(dict(period_semantics='completed'), dict(season=current['season'],week=report),
                           calendar=calendar,now=now,selection='manual')
            period['selection']='automatic'
            if period['eligible']:
                periods.append(period)
        return dict(decision='reconcile',enabled=bool(enabled and UNATTENDED_ENABLED), periods=periods,
                    policy='Tuesday 09:00 America/New_York; final source availability required',
                    reason='Unattended execution disabled' if not (enabled and UNATTENDED_ENABLED) else 'Reconcile all distinct eligible weeks')
    except (ValueError,OSError,KeyError) as exc:
        return dict(decision='blocked',enabled=False,reason=str(exc),periods=[])
