"""Narrow Option 1 bridge, run ONLY with Den Fantasy's configured interpreter.

Preview/reconcile never call a writer. Execute delegates to the unchanged producer.
The JSONL envelope binds a new transaction to a unique HQ request.
"""
import argparse
import csv
from datetime import datetime, timezone, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import traceback

WRITER_STARTED = False


class SourceUnavailable(ValueError):
    """Known unfinished games: eligibility may be checked again without a writer."""


def retry_safe_failure(exc, writer_started):
    """Only known transient acquisition errors before any producer invocation."""
    from urllib.error import URLError, HTTPError
    if writer_started:
        return False
    if isinstance(exc, HTTPError):
        return exc.code in (408,429,500,502,503,504)
    if isinstance(exc, URLError):
        return isinstance(exc.reason, (TimeoutError, ConnectionError))
    return isinstance(exc, (TimeoutError, ConnectionError))


def emit(kind, **data):
    print(json.dumps(dict(kind=kind, **data)), flush=True)


def no_pending_writes(project, season):
    for relative in ('weekly_performance/_internal/locks/weekly_performance.lock', 'data/.step1_refresh.lock'):
        if (project/relative).exists():
            raise ValueError(f'Producer lock exists: {relative}; reconcile the writer before another refresh')
    base = project/f'weekly_performance/_internal/publications/{season}'
    for path in (base/'transactions').glob('*/journal.json'):
        state = json.loads(path.read_text(encoding='utf-8')).get('state')
        if state not in ('committed', 'rolled_back', 'withheld', 'recovered'):
            raise ValueError(f'Unresolved producer transaction: {path} ({state})')


def source_availability(project, season, week):
    """Conservative live schedule screen; producer additionally requires END GAME PBP.

    Never treat schedule scores alone as authenticated production success.
    """
    from urllib.request import Request, urlopen
    from weekly_performance.sources import routes
    url = routes(season)['schedules.csv']
    with urlopen(Request(url, headers={'User-Agent': 'MiniHQWeeklyPreflight/1'}), timeout=45) as response:
        raw = response.read()
    rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    regular = [r for r in rows if r['season'] == str(season) and r['game_type'] == 'REG']
    # Same modern full-season coverage boundary as the producer; it still runs
    # its stronger team/appearance/PBP/participation gates before publication.
    from collections import Counter
    counts = Counter(r[k] for r in regular for k in ('home_team', 'away_team'))
    if len(counts) != 32 or any(n != (17 if season >= 2021 else 16) for n in counts.values()):
        raise ValueError('Source schedule is incomplete; cannot infer a completed week')
    games = [r for r in regular if r['week'] == str(week)]
    if not games or len({r['game_id'] for r in games}) != len(games):
        raise ValueError('Missing or duplicate games in source schedule')
    now = datetime.now(timezone.utc)
    from zoneinfo import ZoneInfo
    for game in games:
        if game['home_score'] in ('', 'NA', 'NaN') or game['away_score'] in ('', 'NA', 'NaN'):
            raise SourceUnavailable(f"Final results unavailable for {game['game_id']}; no refresh started")
        kickoff = datetime.fromisoformat(game['gameday']+'T'+game['gametime']).replace(tzinfo=ZoneInfo('America/New_York'))
        if now < kickoff+timedelta(hours=12):
            raise SourceUnavailable(f"Game {game['game_id']} is too recent; wait for final source results")
    return dict(schedule_sha256=hashlib.sha256(raw).hexdigest(), url=url,
                checked_at=now.isoformat(), scheduled_games=len(games),
                note='Schedule screen passed; producer final PBP and completeness gates remain authoritative')


def publication(project, season, week):
    from weekly_performance.publication import active_week, read_pointer
    state = active_week(project, season, week)
    pointer, _ = read_pointer(project, season)
    return (state, pointer['weeks'].get(str(week)) if pointer else None)


def verify_completion(project, season, week, result, before, started):
    from weekly_performance.publication import owner, public_week
    from weekly_performance.sources import Sources
    from weekly_performance.publication import source_snapshot
    if result.get('complete') is not True or (result.get('season'), result.get('week'), result.get('provider')) != (season, week, 'nflverse'):
        raise ValueError('Producer did not return a matching complete result')
    no_pending_writes(project, season)
    state, info = publication(project, season, week)
    if not state or not info or info == before:
        raise ValueError('No new authenticated generation from this invocation')
    root, _, manifest = state
    base = owner(project, season)
    transaction = Path(result['transaction']).resolve()
    if transaction.parent != (base/'transactions').resolve() or transaction.name != root.name:
        raise ValueError('Producer result does not identify its publication transaction')
    journal_raw = (transaction/'journal.json').read_bytes()
    journal = json.loads(journal_raw)
    if (journal.get('state'), journal.get('season')) != ('committed', season) or week not in journal.get('weeks', []):
        raise ValueError('Producer transaction has no matching committed journal')
    if journal.get('next_pointer', {}).get('weeks', {}).get(str(week)) != info:
        raise ValueError('Transaction and active generation differ')
    if Path(result['folder']).resolve() != root.resolve() or Path(result['public_folder']).resolve() != public_week(base, week).resolve():
        raise ValueError('Producer output paths do not match authenticated publication')
    sources = Sources(source_snapshot(base, root, manifest))
    from weekly_performance.sources import routes
    for name in routes(season):
        if name.startswith('snap_counts_') and name not in sources.manifest['files']:
            continue  # Publication policy, not HQ, governs accepted unknowns.
        clock = datetime.fromisoformat(sources.manifest['files'][name]['retrieved_at'])
        if not started <= clock <= datetime.now(timezone.utc)+timedelta(seconds=5):
            raise ValueError('Source acquisition does not belong to this execution')
    return dict(execution_verified=True, verification_state='verified', publication=info,
                journal_sha256=hashlib.sha256(journal_raw).hexdigest(), transaction=str(transaction),
                season=season, completed_game_week=week, publication_policy=manifest['publication_policy'])


def run(args):
    global WRITER_STARTED
    WRITER_STARTED = False
    project = Path(args.project).resolve()
    sys.path.insert(0, str(project))
    season, week = args.season, args.completed_week
    if not 2000 <= season <= 2100 or not 2 <= args.report_week <= 18 or week != args.report_week-1:
        raise ValueError('Invalid Option 1 reporting/completed-week parameters')
    no_pending_writes(project, season)
    state, before = publication(project, season, week)
    if args.action == 'reconcile':
        evidence = dict(authenticated_saved_output=bool(state), publication=before,
                        verified=bool(state), execution_verified=False, publications=[], event_week=week)
        if state:
            root, _, manifest = state
            evidence['publications'] = [dict(authenticated=True, folder=str(root), version=root.name,
                event_week=week, published_at=manifest.get('generated_at'), publication=before)]
        elif getattr(args, 'check_availability', False):
            try:
                evidence.update(availability=source_availability(project, season, week), source_ready=True)
            except Exception as exc:
                if not isinstance(exc, SourceUnavailable) and not retry_safe_failure(exc, False):
                    raise
                evidence.update(source_ready=False, deferred=True, reason=str(exc))
        return evidence
    emit('stage', message='Checking live source availability')
    try:
        availability = source_availability(project, season, week)
    except SourceUnavailable as exc:
        return dict(deferred=True, source_ready=False, reason=str(exc),
                    execution_verified=False, execution_state='deferred')
    if args.action == 'preview':
        return dict(ready=True, rerun=bool(state), expected_outputs=f'data/{season}/weekly_performance/week_{week:02d}/: six position CSVs; immutable generation, sources, receipts and journal', availability=availability)
    # This child owns the lease until it exits, even after an unexpected HQ host
    # termination. A replacement host cannot overlap an orphaned producer.
    import msvcrt
    lease = open(args.lease, 'a+b')
    try:
        lease.seek(0)
        if not lease.read(1):
            lease.write(b'0'); lease.flush()
        lease.seek(0)
        msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
        no_pending_writes(project, season)
        started = datetime.now(timezone.utc)
        emit('stage', message='Acquiring fresh nflverse sources and running producer publication gates', pid=os.getpid())
        from weekly_performance.workflow import refresh_week
        WRITER_STARTED = True
        result = refresh_week(season, week, project=project)
        emit('stage', message='Authenticating new generation, committed journal and public CSV hashes')
        verified = verify_completion(project, season, week, result, before, started)
        return dict(verified, producer_result=result, availability=availability, execution_state='completed')
    finally:
        lease.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('preview', 'execute', 'reconcile'))
    parser.add_argument('--project', required=True)
    parser.add_argument('--season', type=int, required=True)
    parser.add_argument('--report-week', type=int, required=True)
    parser.add_argument('--completed-week', type=int, required=True)
    parser.add_argument('--request-id', required=True)
    parser.add_argument('--lease', required=True)
    parser.add_argument('--check-availability', action='store_true')
    args = parser.parse_args()
    try:
        result = run(args)
        identity = dict(request_id=args.request_id, season=args.season,
                        reporting_week=args.report_week, completed_game_week=args.completed_week)
        if any(key in result and result[key] != value for key, value in identity.items()):
            raise ValueError('Producer completion identity does not match this request')
        # Verified results already contain season/completed_game_week. Merge once
        # so a successful publication cannot fail while emitting its envelope.
        emit('result', **dict(result, **identity))
    except Exception as exc:
        # Producer exceptions wrap underlying acquisition/transaction errors.
        # No failed writer is automatically classified retry-safe.
        safe = retry_safe_failure(exc, WRITER_STARTED)
        emit('failure', request_id=args.request_id, error=str(exc), retry_safe=safe,
             execution_state='failed_or_withheld', traceback=traceback.format_exc())
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
