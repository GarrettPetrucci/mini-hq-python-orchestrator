"""Audited read-only inspection and non-executable future production plans."""
import json
import os
import subprocess
from pathlib import Path
from .config import ROOT, validate_period, load_operations
from .department_catalog import reject_pending


class InspectionError(RuntimeError):
    def __init__(self, message, execution):
        super().__init__(message)
        self.execution = execution


class InspectionAdapter:
    def __init__(self, app):
        self.app = app
        self.process = None

    def inspect(self, workflow, parameters, cancelled=None):
        reject_pending(workflow)
        parameters = validate_period(parameters)
        project = Path(self.app['source_project']).resolve()
        interpreter = Path(self.app['source_interpreter']).resolve()
        if not project.is_dir() or not interpreter.is_file():
            raise ValueError('Configure an existing source project and Python interpreter in Settings')
        command = [str(interpreter), '-I', '-B', '-X', 'utf8', str(ROOT/'mini_hq/readonly_probe.py'),
                   str(project), workflow, str(parameters['season']), str(parameters['week'])]
        if parameters.get('phase'):
            if parameters['phase'] not in ('WEDNESDAY','SATURDAY'):
                raise ValueError('Invalid injury phase')
            command.append(parameters['phase'])
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
        self.process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding='utf-8', env=env,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            stdout, stderr = self.process.communicate(timeout=90)
            code = self.process.returncode
        except subprocess.TimeoutExpired:
            self.process.kill()
            stdout, stderr = self.process.communicate()
            raise InspectionError('Read-only authentication exceeded 90 seconds',
                dict(interpreter=str(interpreter), cwd=str(ROOT), arguments=command[1:],
                     stdout=stdout, stderr=stderr, exit_code=self.process.returncode, timed_out=True))
        finally:
            self.process = None
        if cancelled and cancelled.is_set():
            raise RuntimeError('Inspection interrupted during shutdown')
        execution = dict(interpreter=str(interpreter), cwd=str(ROOT), arguments=command[1:],
                         stdout=stdout, stderr=stderr, exit_code=code)
        if code:
            raise InspectionError(f'Read-only inspector exited {code}: {stderr[-2500:]} {stdout[-1000:]}', execution)
        try:
            result = json.loads(stdout)
        except ValueError as exc:
            raise InspectionError('Inspector returned invalid JSON: ' + str(exc), execution) from exc
        if result.get('inspection_complete') is not True:
            raise InspectionError('Inspector did not provide a validated result envelope', execution)
        if workflow in {op['id'] for op in load_operations()} and (
                result.get('operation_id')!=workflow or
                (result.get('season'),result.get('week'))!=(parameters['season'],parameters['week'])):
            raise InspectionError('Inspector operation/period identity does not match this request',execution)
        return dict(result, execution=execution)

    def cancel(self):
        process = self.process
        if process and process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass


class ProductionAdapter:
    """Plans can be inspected. There is intentionally no subprocess runner."""
    def __init__(self, app, workflows):
        self.app = app
        self.workflows = {w['id']: w for w in workflows}

    def plan(self, workflow, action, parameters):
        reject_pending(workflow)
        parameters = validate_period(parameters)
        entry = next(e for e in self.workflows[workflow]['entrypoints'] if e['action'] == action)
        if entry.get('requires_open_phase') or entry.get('requires_authenticated_history'):
            if parameters.get('phase') not in ('WEDNESDAY', 'SATURDAY'):
                raise ValueError('Explicit injury phase required; authoritative phase validation is still required')
        arguments = [arg.format(**parameters) for arg in entry['arguments']]
        root = Path(self.app['source_project']).resolve()
        target = arguments[1].replace('.', '/') + '.py' if arguments[0] == '-m' else arguments[0]
        if not (root / target).is_file():
            raise ValueError('Discovered entry point is missing: ' + target)
        interpreter = Path(self.app['source_interpreter'])
        if not interpreter.is_file():
            raise ValueError('Configured source interpreter is missing')
        return dict(interpreter=str(interpreter), cwd=str(root), arguments=['-B', *arguments],
                    enabled=False, approval_required=True,
                    completion_validator=self.workflows[workflow]['completion_validator'],
                    phase_validation_required=bool(entry.get('requires_open_phase')),
                    historical_authentication_required=bool(entry.get('requires_authenticated_history')),
                    blockers=['Production execution lock', 'Later-phase explicit authorization',
                              'Run-time prerequisite, safeguard and publication verification'])

    def execute(self, *args, **kwargs):
        raise PermissionError('Production execution remains disabled')
