"""One child, two drained streams, no source or receipt authentication."""
from datetime import datetime, timezone
import codecs
import json
import os
import re
from pathlib import Path
import subprocess
import threading
import time
from uuid import uuid4


class OperationAdapter:
    def __init__(self, app, directory):
        self.app = app
        self.directory = Path(directory).resolve()
        self.lease = self.directory/'weekly_producer.lease'

    def busy(self):
        from .operation_runner import producer_lease, WriterBusy
        try:
            with producer_lease(self.lease):
                pass
        except WriterBusy:
            return True
        project = Path(self.app['source_project'])
        return any((project/p).exists() for p in (
            'weekly_performance/_internal/locks/weekly_performance.lock',
            'data/.step1_refresh.lock', 'weekly_injury_reports/.writer.lock',
            'weekly_consensus_rankings/_internal/collection/.hq_sources.lock'))

    def execute(self, number, parameters, run_id, progress=None):
        project = Path(self.app['source_project']).resolve()
        interpreter = Path(self.app['source_interpreter']).resolve()
        if not interpreter.is_file():
            raise ValueError('Configured producer interpreter is missing')
        command = [str(interpreter), '-I', '-B', '-u', '-X', 'utf8',
            str(Path(__file__).with_name('operation_runner.py')),
            '--project', str(project), '--operation', str(number),
            '--season', str(parameters['season']), '--week', str(parameters['week']),
            '--lease', str(self.lease)]
        if str(number) in ('2006','2007'):
            command += ['--statistics-mode',parameters.get('statistics_mode','data')]
        if parameters.get('statistics_dependency'):
            command += ['--statistics-dependency',json.dumps(parameters['statistics_dependency'],separators=(',',':'))]
        if parameters.get('visual_mode'):
            command += ['--visual-mode', parameters['visual_mode']]
        if parameters.get('visual_mode')=='full':
            command += ['--reuse-history',json.dumps(parameters.get('reuse_history',[]),separators=(',',':'))]
        for key in ('phase', 'occurrence', 'deadline'):
            if key=='occurrence' and parameters.get('manual_run') is True:
                continue  # Manual selection has no scheduled Rankings window identity.
            if parameters.get(key):
                command += ['--'+key, str(parameters[key])]
        if parameters.get('use_ollama') is True:
            command += ['--use-ollama']
        prefix = self.directory/'logs'/f'run_{run_id:06d}_{uuid4().hex}'
        paths = {name:Path(str(prefix)+'.'+name+'.log') for name in ('stdout','stderr')}
        # Open destinations before spawning: persistence failure leaves no unseen child.
        with paths['stdout'].open('xb') as out, paths['stderr'].open('xb') as err:
            started = datetime.now(timezone.utc)
            clock = time.monotonic()
            process = subprocess.Popen(command, cwd=project, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8',
                         DEN_FANTASY_SEASON=str(parameters['season'])),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            errors = []
            # Reuse the existing stdout drain/progress callback. No polling or
            # execution state is added to the producer; these are observations.
            live=parameters.get('manual_run') is True and parameters.get('visual_mode') in ('full','visual')
            target=parameters['week']
            steps={};active=None;last_output=0.0
            marker=re.compile(r'^\[(200[134567]|300[1-4])\] (.+) \[(RUNNING|OK|FAILED)\]$')
            def relay(line):
                nonlocal active,last_output
                match=marker.fullmatch(line)
                at=datetime.now(timezone.utc).isoformat()
                if match:
                    operation,label,state=match.groups()
                    if state=='RUNNING':
                        step=steps.setdefault(operation,dict(number=operation,season=parameters['season'],
                            week=target,
                            phase=parameters.get('phase') if operation in ('2004','2005','3003','3004') else None,
                            started_at=at))
                        step.update(state=state,stage=label);active=operation
                    else:
                        step=steps.get(operation)
                        if step is None:return  # A missing start has no timing evidence.
                        step.update(state=state,finished_at=at);active=None
                    last_output=time.monotonic()
                elif active and line.strip() and not line.startswith('MINI_HQ_EXECUTION ') and set(line.strip())-set('=-_ '):
                    # At most one actual output-line update per second, driven by
                    # arrivals only. Start/end markers are always immediate.
                    if time.monotonic()-last_output<1:return
                    step=steps[active];step['stage']=line.strip()[:160];last_output=time.monotonic()
                else:return
                if progress:
                    try:
                        progress('Producer step '+step['state'],dict(producer_step=dict(step),
                            stdout_path=str(paths['stdout']),stderr_path=str(paths['stderr']),
                            observed_at=at))
                    except Exception as exc:errors.append('Progress persistence: '+str(exc))

            def drain(source, destination):
                writable = True
                decoder=codecs.getincrementaldecoder('utf-8')(errors='replace');pending=''
                try:
                    while True:
                        chunk = source.read1(65536)
                        if not chunk:
                            break
                        if writable:
                            try:
                                destination.write(chunk); destination.flush()
                            except OSError as exc:
                                errors.append('Output persistence: '+str(exc)); writable = False
                        if live and destination is out and writable:
                            pending+=decoder.decode(chunk)
                            while '\n' in pending:
                                line,pending=pending.split('\n',1);relay(line.rstrip('\r'))
                finally:
                    source.close()
            threads = [threading.Thread(target=drain, args=(source, destination))
                       for source,destination in ((process.stdout,out),(process.stderr,err))]
            for thread in threads:
                thread.start()
            try:
                if progress:
                    try:
                        progress('Producer child started', dict(pid=process.pid,
                            started_at=started.isoformat(), command=command,
                            stdout_path=str(paths['stdout']), stderr_path=str(paths['stderr'])))
                    except Exception as exc:
                        errors.append('Progress persistence: '+str(exc))
            finally:
                # Wait even after callbacks fail; keep capacity around the live child.
                code = process.wait()
                for thread in threads:
                    thread.join()
            elapsed = time.monotonic()-clock
            ended = datetime.now(timezone.utc)
        execution = dict(pid=process.pid, command=command, cwd=str(project), exit_code=code,
            started_at=started.isoformat(), finished_at=ended.isoformat(),
            elapsed_seconds=elapsed, **{name+'_path':str(path) for name,path in paths.items()})
        result=dict(launcher='subprocess', execution=execution, exit_code=code,
            execution_state='writer_busy' if code==75 else 'completed' if code==0 and not errors else 'failed',
            execution_verified=False, error='; '.join(errors) if errors else
                None if code in (0,75) else f'Producer exited {code}; see stdout/stderr logs')
        from .operation_runner import EVIDENCE_PREFIX
        with paths['stdout'].open(encoding='utf-8',errors='replace') as stream:
            for line in stream:
                if line.startswith(EVIDENCE_PREFIX):
                    evidence=json.loads(line[len(EVIDENCE_PREFIX):])
                    result['producer_steps']=evidence['steps']
                    result['reused_operations']=evidence.get('reused',[])
                    own=next((s for s in evidence['steps'] if s['number']==str(number) and s['state']=='OK'),None)
                    if own: result['producer_inputs']=own.get('inputs')
                    if str(number) in ('2006','2007'):
                        from .statistics_bridge import verified_envelope
                        result['execution_verified']=verified_envelope(evidence,str(number),parameters,code,expected_window=(started,ended))
                        result['statistics']=evidence.get('statistics')
                        if code==0 and not result['execution_verified']:
                            result['execution_state']='failed';result['error']='FFP statistical readback was not verified'
        return result
