import argparse
import json
import sys
import subprocess
import time
from pathlib import Path
from .config import ROOT, load_config, load_operations
from .controller import Controller
from .store import Store


class InstanceLock:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.stream = (directory/'app.lock').open('a+b')
        self.stream.seek(0)
        self.stream.write(b'0')
        self.stream.flush()
        self.stream.seek(0)
        try:
            if sys.platform == 'win32':
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            raise RuntimeError('Mini HQ is already running for this data directory')
        self.held=True

    def owned(self,directory):
        return self.held and not self.stream.closed and Path(self.stream.name).resolve()==(Path(directory)/'app.lock').resolve()

    def close(self):
        self.held=False
        self.stream.close()


def main():
    parser = argparse.ArgumentParser(description='Mini HQ desktop. Confirm real Option 1 on the post-it board; other production remains locked.')
    parser.add_argument('--data-dir', type=Path, default=ROOT/'runtime')
    parser.add_argument('--inspect', choices=('consensus_rankings', 'injury_reports', 'website_publisher',
        'weekly_data','best_team','target_share',*(op['id'] for op in load_operations())))
    parser.add_argument('--season', type=int)
    parser.add_argument('--week', type=int)
    parser.add_argument('--background',action='store_true',help='Start with the office hidden')
    parser.add_argument('--host',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--status',action='store_true')
    parser.add_argument('--exit',action='store_true')
    parser.add_argument('--operations',action='store_true')
    parser.add_argument('--pause',action='store_true')
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--startup',choices=('status','enable','disable'))
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 11):
        parser.error('Mini HQ requires Python 3.11')
    directory = args.data_dir.resolve()
    if not directory.is_relative_to(ROOT):
        parser.error('Mini HQ state must stay inside the Mini HQ project')
    app, workflows = load_config()
    if args.startup:
        from .startup import StartupManager
        manager=StartupManager()
        print(json.dumps(manager.status() if args.startup=='status' else manager.set_enabled(args.startup=='enable'),indent=2))
        return 0
    from .background import request
    command='exit' if args.exit else 'status' if args.status else 'pause' if args.pause or args.resume else 'operations' if args.operations else 'open'
    if args.exit or args.status or args.pause or args.resume:
        try:
            print(json.dumps(request(directory,command,paused=args.pause),indent=2))
            return 0
        except (OSError,RuntimeError) as exc:
            print('No reachable background host: '+str(exc),file=sys.stderr)
            return 1
    # Console Python is only a launcher. The actual host uses the project's
    # pythonw, with no console attached, regardless of VS Code's lifetime.
    if not args.inspect and not args.host and sys.executable.lower().endswith('python.exe'):
        child=subprocess.Popen([str(ROOT/'.venv/Scripts/pythonw.exe'),'-B','-m','mini_hq','--host',*sys.argv[1:]],
            cwd=ROOT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        for _ in range(60):
            try:
                request(directory,'status')
                return 0
            except (OSError,RuntimeError):
                if child.poll() is not None:
                    return child.returncode
                time.sleep(0.1)
        raise RuntimeError('Background startup timed out; see runtime/background_errors.log')
    try:
        lock = InstanceLock(directory)
    except RuntimeError as exc:
        for _ in range(30):
            try:
                if args.inspect:
                    reply=request(directory,'submit',operation=args.inspect,mode='read_only',parameters=dict(
                        season=args.season or app['season'],week=args.week or app['week']))
                    for _ in range(240):
                        run=request(directory,'run',run_id=reply['run_id'])
                        if run['state'] in ('SUCCESS','FAILED','DISABLED'):
                            print(json.dumps(run,indent=2)); return 0 if run['state']=='SUCCESS' else 1
                        time.sleep(0.5)
                    raise TimeoutError('Inspection remains active; view Operations')
                request(directory,'status' if args.background else command)
                return 0
            except OSError:
                time.sleep(0.1)
        print(str(exc),file=sys.stderr); return 1
    store = Store(directory, workflows)
    controller = Controller(store, app, workflows,preserve_pending=True)
    host=None
    try:
        if args.inspect:
            run = controller.submit(args.inspect, 'read_only', dict(
                season=args.season if args.season is not None else app['season'],
                week=args.week if args.week is not None else app['week']))
            controller.tick()
            controller.tick()
            record = store.run(run)
            if record['result']:
                record['result'] = json.loads(record['result'])
                record['result'].pop('execution', None)
            record['parameters'] = json.loads(record['parameters'])
            print(json.dumps(record, indent=2))
            return 0 if record['state'] == 'SUCCESS' else 1
        import tkinter as tk
        from .gui import Application
        root = tk.Tk()
        try:
            application=Application(root, app, workflows, controller, store)
            from .background import BackgroundHost
            host=BackgroundHost(root,application,controller,store,owner_lock=lock)
            host.start(hidden=args.background)
            if args.operations:
                host.commands.put('operations')
        except Exception:
            root.destroy()
            raise
        root.mainloop()
    finally:
        if host:
            host.cleanup()
            controller.begin_drain()
        controller.shutdown()
        # GUI close normally closes its connection first.
        try:
            store.close()
        except Exception:
            pass
        lock.close()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception:
        import traceback
        (ROOT/'runtime').mkdir(exist_ok=True)
        with (ROOT/'runtime/background_errors.log').open('a',encoding='utf-8') as log:
            traceback.print_exc(file=log)
        raise
