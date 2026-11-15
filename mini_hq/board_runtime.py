"""Read-only execution durations. No scheduler, adapter, persistence or job access."""
from datetime import datetime, timezone
import json
import math

MISSING = '\u2014'
LIVE_MAX_AGE = 3.0
TERMINAL = frozenset(('SUCCESS', 'FAILED', 'INTERRUPTED'))
STATES = TERMINAL | frozenset(('RUNNING', 'QUEUED', 'WAITING_FOR_DEPENDENCY', 'APPROVAL_REQUIRED'))


def object_value(value):
    if isinstance(value, dict):return value
    try:
        result=json.loads(value or '{}')
        return result if isinstance(result,dict) else {}
    except (ValueError,TypeError):return {}


def timestamp(value):
    try:
        result=datetime.fromisoformat(value.replace('Z','+00:00'))
        return result if result.tzinfo is not None else None
    except (ValueError,TypeError,AttributeError):return None


def seconds_value(value):
    return float(value) if type(value) in (int,float) and math.isfinite(value) and value>=0 else None


def duration_label(seconds):
    value=seconds_value(seconds)
    if value is None:return MISSING
    total=int(value);hours,remainder=divmod(total,3600);minutes,seconds=divmod(remainder,60)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}'


def execution_duration(run, events, now, observed, *, complete=True):
    """Return (seconds, live). Missing or ambiguous execution boundaries stay unknown."""
    if not run or run.get('mode')!='real' or not complete:return None,False
    state=run.get('state');start=timestamp(run.get('started_at'))
    result=object_value(run.get('result'));params=object_value(run.get('parameters'))
    if (state not in STATES or start is None or now.tzinfo is None or start>now or
            result.get('skipped_authenticated') or result.get('deferred') or
            result.get('execution_state')=='skipped'):
        return None,False
    if result.get('launcher')=='subprocess' and state in TERMINAL:
        if result.get('execution_state')=='interrupted':return None,False
        execution=object_value(result.get('execution'))
        return seconds_value(execution.get('elapsed_seconds')),False
    # Recovery ends the metadata request, not necessarily the orphaned writer.
    # Its recorded wall duration can include downtime and is not execution proof.
    message=run.get('message','')
    if (state=='INTERRUPTED' or result.get('execution_state') in ('interrupted','interrupted_or_failed') or
            message.startswith(('HOLD: interrupted profile request','Interrupted before verified completion'))):
        return None,False
    end=timestamp(run.get('ended_at'))
    if run.get('ended_at') and (end is None or end<start or end>now):return None,False
    if state=='RUNNING' and (not observed or end is not None):return None,False
    # Reconstruct only explicit execution intervals. Repeated progress events do
    # not restart the clock; queued/approval/dependency intervals never accrue.
    total=0.0;cursor=start;running=True;seen_running=False;paused=False;last=start
    for event in events:
        event_state=event.get('state')
        if event_state not in STATES:continue
        at=timestamp(event.get('timestamp'))
        if at is None:return None,False
        if at<start:
            if not seen_running:continue
            return None,False
        if at<last or at>now:return None,False
        last=at
        if not seen_running:
            if event_state!='RUNNING':continue
            seen_running=True
            continue
        if running and event_state!='RUNNING':
            boundary=end if event_state in TERMINAL and end is not None else at
            if boundary<cursor:return None,False
            total+=(boundary-cursor).total_seconds();running=False
            if event_state not in TERMINAL:paused=True
        elif not running and event_state=='RUNNING':
            cursor=at;running=True
    retries=params.get('retry_count',0)
    if (type(retries) is int and retries>0 or params.get('deferred_until') or params.get('retry_at')) and not paused:
        return None,False
    if paused:
        if not seen_running:return None,False
        if running:
            boundary=now if state=='RUNNING' else end if state in TERMINAL else None
            if boundary is None or boundary<cursor:return None,False
            total+=(boundary-cursor).total_seconds()
        elif state=='RUNNING':return None,False
        return total,state=='RUNNING'
    if state=='RUNNING':return (now-start).total_seconds(),True
    if state not in TERMINAL:return None,False
    recorded=result.get('elapsed_seconds')
    if recorded is not None:
        recorded=seconds_value(recorded)
        if recorded is None:return None,False
        if end is not None and abs(recorded-(end-start).total_seconds())>1:return None,False
        return recorded,False
    return ((end-start).total_seconds(),False) if end is not None else (None,False)


def runtime_cells(table, age=0.0):
    """Pure clock projection from one observation; never poll storage from a timer."""
    current=table.get('run_time_seconds')
    if table.get('runtime_live'):
        current=current+age if current is not None and 0<=age<=LIVE_MAX_AGE else None
    return duration_label(current),duration_label(table.get('previous_run_time_seconds'))


class RuntimeHistoryCache:
    """One bulk history read per existing presentation refresh; cache event streams."""
    def __init__(self):
        self.token=None;self.events={}

    def read(self,store,operation_ids,revision,now,observed,parameters=None):
        identifiers=tuple(operation_ids)
        if not identifiers:return {}
        marks=','.join('?' for _ in identifiers)
        period=" AND json_extract(parameters,'$.season')=? AND json_extract(parameters,'$.week')=?" if parameters else ''
        values=identifiers+((parameters['season'],parameters['week']) if parameters else ())
        runs=store.rows(f"""SELECT * FROM (
            SELECT *,ROW_NUMBER() OVER(PARTITION BY operation_id ORDER BY id DESC) AS runtime_order
            FROM runs WHERE operation_id IN ({marks}) AND mode='real'{period} AND started_at IS NOT NULL
            AND state IN ('RUNNING','QUEUED','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED','SUCCESS','FAILED','INTERRUPTED')
            AND COALESCE(json_extract(CASE WHEN json_valid(result) THEN result ELSE '{{}}' END,'$.skipped_authenticated'),0)!=1
            AND COALESCE(json_extract(CASE WHEN json_valid(result) THEN result ELSE '{{}}' END,'$.deferred'),0)!=1
            AND COALESCE(json_extract(CASE WHEN json_valid(result) THEN result ELSE '{{}}' END,'$.execution_state'),'')!='skipped'
            ) WHERE runtime_order<=2 ORDER BY id DESC""",values)
        token=(revision,tuple(tuple(run.get(key) for key in ('id','state','started_at','ended_at','updated_at','parameters','result')) for run in runs))
        if token!=self.token:
            events={run['id']:[] for run in runs}
            if runs:
                run_marks=','.join('?' for _ in runs)
                rows=store.rows(f"""SELECT * FROM (
                    SELECT run_id,state,timestamp,id,ROW_NUMBER() OVER(PARTITION BY run_id ORDER BY id) AS runtime_event_order
                    FROM events WHERE run_id IN ({run_marks})
                    ) WHERE runtime_event_order<=2001 ORDER BY id""",tuple(run['id'] for run in runs))
                for event in rows:events[event['run_id']].append(event)
            self.events=events;self.token=token
        result={}
        for identifier in identifiers:
            pair=[run for run in runs if run['operation_id']==identifier]
            values=[]
            for index,run in enumerate(pair):
                events=self.events.get(run['id'],[])
                values.append(execution_duration(run,events,now,observed if index==0 else False,complete=len(events)<=2000))
            seconds,live=values[0] if values else (None,False)
            previous=values[1][0] if len(values)>1 else None
            result[identifier]=dict(run_time_seconds=seconds,previous_run_time_seconds=previous,
                runtime_live=live,runtime_run_id=pair[0]['id'] if pair else None,
                previous_runtime_run_id=pair[1]['id'] if len(pair)>1 else None,
                runtime_observed_at=now.isoformat())
        return result
