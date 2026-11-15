"""Option 1 subprocess adapter; other production operations have no runner."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import uuid
from .config import ROOT
from .periods import calendar_for, resolve

OPTION = 'refresh_weekly_data'
# Reviewed capability; each controller still requires explicit persisted enablement.
UNATTENDED_ENABLED = True
AUTOMATION_SETTING = 'option1_automation_enabled'


def automation_enabled(store):
    return UNATTENDED_ENABLED and store.setting(AUTOMATION_SETTING, False) is True


class WeeklyAdapter:
    def __init__(self, app):
        self.app = app

    def period(self, parameters, selection='manual', now=None):
        return resolve(dict(period_semantics='completed'), parameters,
                       calendar=calendar_for(self.app['source_project']), selection=selection, now=now)

    def invoke(self, action, period, progress=None, *, check_availability=False):
        if not period['eligible']:
            raise ValueError(period['reason'])
        project = Path(self.app['source_project']).resolve()
        interpreter = Path(self.app['source_interpreter']).resolve()
        # Verified Den Fantasy venv, not the GUI interpreter or an arbitrary exe.
        if interpreter != project/'venv/Scripts/python.exe' or not interpreter.is_file():
            raise ValueError('Option 1 requires the verified Den Fantasy venv/Scripts/python.exe')
        token = uuid.uuid4().hex
        lease = ROOT/'runtime/weekly_producer.lease'
        lease.parent.mkdir(parents=True, exist_ok=True)
        command = [str(interpreter), '-I', '-B', '-u', '-X', 'utf8', str(ROOT/'mini_hq/weekly_bridge.py'), action,
                   '--project', str(project), '--season', str(period['season']),
                   '--report-week', str(period['reporting_week']), '--completed-week', str(period['completed_game_week']),
                   '--request-id', token, '--lease', str(lease)]
        if check_availability:
            command.append('--check-availability')
        started = datetime.now(timezone.utc)
        events, envelope = [], None
        process = subprocess.Popen(command, cwd=project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding='utf-8', errors='replace',
                                   env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8', DEN_FANTASY_SEASON=str(period['season'])),
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if progress:
            progress('Option 1 bridge started', dict(pid=process.pid, request_id=token))
        for line in process.stdout:
            try:
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError('Non-object log')
            except ValueError:
                event = dict(kind='producer_log', message=line.rstrip())
            # Full output streams to durable JSONL. Bound the result metadata.
            events.append(event)
            events = events[-100:]
            if progress:
                progress(event.get('message', event.get('error', event.get('kind', 'Producer output'))), event)
            if event.get('kind') == 'result':
                envelope = event
        code = process.wait()
        ended = datetime.now(timezone.utc)
        identity = dict(request_id=token, season=period['season'], reporting_week=period['reporting_week'], completed_game_week=period['completed_game_week'])
        valid = bool(envelope) and all(envelope.get(k) == v for k, v in identity.items())
        verified = code == 0 and valid and envelope.get('execution_verified') is True
        failure = next((e for e in reversed(events) if e.get('kind') == 'failure'), {})
        return dict(envelope or {}, execution_verified=verified,
                    deferred=bool(code == 0 and valid and envelope.get('deferred') is True and envelope.get('source_ready') is False),
                    ready=bool(code == 0 and valid and envelope.get('ready')),
                    error=None if (verified if action == 'execute' else code == 0 and valid) else failure.get('error', (envelope or {}).get('reason', 'Missing, mismatched or unverified bridge completion')),
                    retry_safe=bool(code != 0 and failure.get('request_id') == token and failure.get('retry_safe') is True),
                    execution_state='completed' if code == 0 else 'failed',
                    execution=dict(interpreter=str(interpreter), cwd=str(project), arguments=command[1:], exit_code=code,
                                   request_id=token, started_at=started.isoformat(), finished_at=ended.isoformat(),
                                   elapsed_seconds=(ended-started).total_seconds(), events=events))

    def preview(self, parameters):
        period = self.period(parameters)
        if not period['eligible']:
            raise ValueError(period['reason'])
        result = self.invoke('preview', period)
        if not result['ready']:
            raise ValueError(result['error'])
        return dict(result, period=period)

    def execute(self, parameters, progress=None):
        period = parameters['resolved_period']
        checked = self.period(dict(season=period['season'], week=period['reporting_week']))
        if not checked['eligible']:
            raise ValueError(checked['reason'])
        if (parameters['season'], parameters['week'], period['completed_game_week']) != (checked['season'], checked['reporting_week'], checked['completed_game_week']):
            raise ValueError('Persisted Option 1 period identity mismatch')
        if period['selection']=='automatic':
            # A pending request can outlive a host or another writer. Reconcile
            # again at dispatch, without fabricating a successful HQ execution.
            evidence=self.invoke('reconcile',period,check_availability=True)
            if evidence.get('error') or evidence.get('deferred'):
                return evidence
            if evidence.get('authenticated_saved_output'):
                return dict(evidence,execution_verified=False,execution_state='skipped',skipped_authenticated=True)
            if evidence.get('source_ready') is not True:
                raise ValueError('Automatic dispatch lacks verified source readiness')
        return self.invoke('execute', period, progress)
