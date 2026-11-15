"""Read-only Rankings catch-up window. Mirrored byte-for-byte in producer contract."""
from pathlib import Path
from datetime import datetime,date,time,timedelta,timezone
from zoneinfo import ZoneInfo
from collections import Counter
import csv,io,json,hashlib
EASTERN=ZoneInfo('America/New_York')
RULES=dict(catch_up_days=(2,3,4),max_catch_up_hours=72,kickoff_buffer_minutes=30,
           provider_max_age_hours=24,schedule_max_age_hours=48,
           catch_up_starts='09:00',catch_up_retry_minutes=60,initial_acquisitions=9,catch_up_acquisitions=9,
           occurrence_anchor='report-week Tuesday 14:30 Eastern',saved_output_auth='current completion and retained raw acquisition')
URL='https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv'
def read(path):return json.loads(Path(path).read_bytes())
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def aware(value):
    at=datetime.fromisoformat(value.replace('Z','+00:00'))
    if at.tzinfo is None:raise ValueError('Aware authority timestamp required')
    return at
def contained(root,relative):
    root=Path(root).resolve();path=(root/relative).resolve()
    if not path.is_relative_to(root):raise ValueError('Schedule authority escapes owner')
    return path
def week_start(project,season,week):
    calendar=read(Path(project)/'weekly_injury_reports/data/report_calendar.json')
    start=date.fromisoformat(calendar[str(season)]['week_01_monday'])
    if start.weekday()!=0 or not 1<=week<=18:raise ValueError('Reviewed reporting calendar required')
    return datetime.combine(start+timedelta(weeks=week-1),time.min,EASTERN)
def authority(project,season,week,now):
    """Authenticate only the saved schedule authority, without collecting a source."""
    if now.tzinfo is None:raise ValueError('Aware window clock required')
    base=Path(project)/f'weekly_performance/_internal/publications/{season}'
    pointer_path=base/'current.json';pointer=read(pointer_path)
    if pointer.get('schema_version')!=1 or pointer.get('season')!=season:raise ValueError('Invalid Weekly schedule pointer')
    info=pointer['weeks'].get(str(week-1))
    if not info:raise ValueError('No authenticated prior-week schedule authority; never infer kickoff')
    if Path(info['generation']).parts[:1]!=('generations',):raise ValueError('Invalid saved generation owner')
    generation=contained(base,info['generation']);manifest_path=generation/'bundle_manifest.json';manifest=read(manifest_path)
    if sha(manifest_path)!=info['sha256'] or (manifest.get('season'),manifest.get('week'))!=(season,week-1) or manifest.get('publication_policy',{}).get('publishable') is not True:
        raise ValueError('Saved schedule generation is unauthenticated')
    journal=read(base/'transactions'/generation.name/'journal.json')
    if journal.get('state')!='committed' or journal.get('next_pointer',{}).get('weeks',{}).get(str(week-1))!=info:
        raise ValueError('Schedule generation lacks matching committed journal')
    if manifest.get('schema_version')==2:
        snapshot=manifest['source_snapshot'];root=contained(project,snapshot['path'])
        if not root.is_relative_to((Path(project)/'weekly_performance/_sources').resolve()):raise ValueError('Unexpected source authority owner')
        source_manifest=root/'sources.json'
        if sha(source_manifest)!=snapshot['manifest_sha256'] or snapshot['files'].get('schedules.csv')!=sha(root/'schedules.csv'):
            raise ValueError('Schedule source snapshot hash mismatch')
    elif manifest.get('schema_version')==1:
        root=generation/'sources';source_manifest=root/'sources.json'
        if manifest['files'].get('sources/sources.json')!=sha(source_manifest) or manifest['files'].get('sources/schedules.csv')!=sha(root/'schedules.csv'):
            raise ValueError('Embedded schedule hash mismatch')
    else:raise ValueError('Unsupported schedule generation')
    sources=read(source_manifest);record=sources['files']['schedules.csv'];retrieved=aware(record['retrieved_at'])
    if sources.get('season')!=season or record.get('url')!=URL or record['sha256']!=sha(root/'schedules.csv'):
        raise ValueError('Wrong season/source route or changed schedule bytes')
    if not timedelta(0)<=now-retrieved<=timedelta(hours=RULES['schedule_max_age_hours']):raise ValueError('Schedule authority is future or older than 48h')
    rows=list(csv.DictReader(io.StringIO((root/'schedules.csv').read_text(encoding='utf-8-sig'))))
    regular=[r for r in rows if r['season']==str(season) and r['game_type']=='REG']
    counts=Counter(r[k] for r in regular for k in ('home_team','away_team'))
    if len(counts)!=32 or any(n!=17 for n in counts.values()) or len({r['game_id'] for r in regular})!=len(regular):
        raise ValueError('Incomplete or duplicate regular-season schedule; no guessed cutoff')
    games=[r for r in regular if r['week']==str(week)]
    if not games:raise ValueError('Missing requested reporting-week games')
    start=week_start(project,season,week);kickoffs=[]
    for game in games:
        at=datetime.fromisoformat(game['gameday']+'T'+game['gametime']).replace(tzinfo=EASTERN)
        if not start<=at<start+timedelta(days=8):raise ValueError('Kickoff/reporting week mismatch')
        kickoffs.append(at)
    evidence=dict(pointer_sha256=sha(pointer_path),generation_sha256=info['sha256'],schedule_sha256=record['sha256'],retrieved_at=retrieved.isoformat(),
                  season=season,week=week,earliest_kickoff=min(kickoffs).isoformat())
    evidence['evidence_id']=hashlib.sha256(json.dumps(evidence,sort_keys=True).encode()).hexdigest()
    return evidence
def candidate(project,season,week,now):
    if now.tzinfo is None:raise ValueError('Aware clock required')
    start=week_start(project,season,week);local=now.astimezone(EASTERN)
    # Current report period only; no older/future week identity may be manufactured.
    if not start.date()<=local.date()<(start+timedelta(days=7)).date():return None
    slot=datetime.combine((start+timedelta(days=1)).date(),time(14,30),EASTERN)
    if local.weekday()==1:
        end=datetime.combine(local.date(),time(18,30),EASTERN)
    elif local.weekday() in RULES['catch_up_days']:
        if local.weekday()==2 and local.time()<time(9):return None
        end=slot.astimezone(timezone.utc)+timedelta(hours=RULES['max_catch_up_hours'])
    else:return None
    if now<slot or now>end:return None
    proof=authority(project,season,week,now)
    cutoff=aware(proof['earliest_kickoff'])-timedelta(minutes=RULES['kickoff_buffer_minutes'])
    # Exclusive buffer/max-catch-up cutoff; original Tuesday :30 deadline inclusive.
    if now>=cutoff or (local.weekday()!=1 and now>=end):return None
    deadline=min(end,cutoff,aware(proof['retrieved_at'])+timedelta(hours=RULES['schedule_max_age_hours'])).astimezone(EASTERN)
    return dict(season=season,week=week,phase=None,occurrence=slot.isoformat(),deadline=deadline.isoformat(),kickoff_evidence_id=proof['evidence_id'])
def require_window(project,ctx,now):
    value=candidate(project,ctx['season'],ctx['week'],now)
    if value is None or value['occurrence']!=ctx['occurrence']:raise ValueError('Rankings occurrence outside safe current-week/kickoff window')
    return value
