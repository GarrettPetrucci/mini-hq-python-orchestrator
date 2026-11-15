"""Option 2 child entrypoint. Only execute may call the installed live producer."""
import argparse
import json
from pathlib import Path
import sys


def clean_writer(project):
    from player_profiles.execution import require_clean_writer_state
    from weekly_performance.locking import check_old_lock
    check_old_lock(project)
    # DEN lock_path() creates its parent even for inspection. Read the same
    # installed lock location directly to keep authentication strictly read-only.
    if (project/'weekly_performance/_internal/locks/weekly_performance.lock').exists():
        raise ValueError('Shared DEN writer lock exists; review active/interrupted writer, never remove its lock')
    require_clean_writer_state(project)


def run(action, project, season, context=None):
    from player_profiles import execution as ex, master_publication as pub
    project = Path(project).resolve()
    if action == 'prepare':
        clean_writer(project)
        # Authenticate public bytes and embedded season, never infer from menu week.
        directory, _ = pub.current(project)
        provenance = json.loads((directory/'provenance.json').read_bytes())
        from player_profiles.master_sources import load_capture
        capture, _ = load_capture(provenance['source_capture'])
        if capture['season'] != season:
            raise ValueError('Authenticated profile baseline belongs to another season')
        return dict(expected_previous_generation=directory.name, season=season,
                    source_completed_at=capture.get('completed_at'), source_mode=capture.get('mode'))
    ctx = ex.context(context, season)
    if ctx != context:
        raise ValueError('Persisted execution context must be canonical')
    if action == 'authenticate':
        clean_writer(project)
        receipt = ex.authenticate_completion(project, ctx, require_current=True)
        clean_writer(project)
        return receipt
    if action != 'execute':
        raise ValueError('Unsupported profile bridge action')
    from player_profiles.refresh_master import refresh
    # No replay, recovery, CLI fallback or retry route exists in this bridge.
    refresh(project, season, require_live_sources=True, execution_context=ctx)
    return dict(producer_returned=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('prepare', 'execute', 'authenticate'))
    parser.add_argument('--project', required=True)
    parser.add_argument('--season', required=True, type=int)
    parser.add_argument('--context')
    args = parser.parse_args()
    project = Path(args.project).resolve()
    sys.path.insert(0, str(project))
    try:
        result = run(args.action, project, args.season, json.loads(args.context) if args.context else None)
        print(json.dumps(dict(kind='result', action=args.action, result=result)), flush=True)
        return 0
    except Exception as exc:
        print(json.dumps(dict(kind='failure', action=args.action, error=str(exc))), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
