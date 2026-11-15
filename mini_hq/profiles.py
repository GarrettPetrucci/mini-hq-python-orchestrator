"""Dedicated season-wide Option 2 adapter, called on a controller worker only."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
from uuid import UUID
from .config import ROOT

OPTION = 'refresh_player_profiles'
MANUAL_SETTING = 'option2_manual_production_enabled'
AUTOMATION_SETTING = 'option2_automation_enabled'
# Automatic dispatch requires a separate policy review/activation release.
UNATTENDED_ENABLED = True


def authorized(store, operation, trigger):
    setting = MANUAL_SETTING if trigger == 'manual' else AUTOMATION_SETTING
    return (operation.get('production_enabled') is True and
            store.setting(setting, False) is True and
            (trigger == 'manual' or UNATTENDED_ENABLED))


def request_id(value):
    parsed = UUID(value)
    if parsed.version != 4 or parsed.hex != value:
        raise ValueError('Option 2 requires a canonical UUID4 request ID')
    return parsed.hex


def verified_receipt(receipt, context):
    """Validate the independent API envelope; the API authenticates durable bytes."""
    return (isinstance(receipt, dict) and receipt.get('authenticated') is True and
            receipt.get('current_required') is True and receipt.get('context') == context and
            isinstance(receipt.get('generation'), str) and len(receipt['generation']) == 64 and
            receipt['generation'] != context['expected_previous_generation'] and
            isinstance(receipt.get('transaction'), str) and len(receipt['transaction']) == 32)


class ProfileAdapter:
    bridge_name = 'profiles_bridge.py'
    def __init__(self, app):
        self.app = app

    def invoke(self, action, season, context=None, progress=None):
        project = Path(self.app['source_project']).resolve()
        interpreter = Path(self.app['source_interpreter']).resolve()
        if interpreter != project/'venv/Scripts/python.exe' or not interpreter.is_file():
            raise ValueError('Option 2 requires Den Fantasy venv/Scripts/python.exe')
        command = [str(interpreter), '-I', '-B', '-u', '-X', 'utf8',
                   str(ROOT/'mini_hq'/self.bridge_name), action,
                   '--project', str(project), '--season', str(season)]
        if context is not None:
            command += ['--context', json.dumps(context)]
        started = datetime.now(timezone.utc)
        process = subprocess.Popen(command, cwd=project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace',
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8', DEN_FANTASY_SEASON=str(season)),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        result, events, callback_error = None, [], None
        def report(stage, data):
            nonlocal callback_error
            if progress and callback_error is None:
                try:
                    progress(stage, data)
                except Exception as exc:
                    # Drain the pipe and wait for the writer even after an HQ
                    # persistence error. Never release capacity around a live child.
                    callback_error = exc
        try:
            report('Option 2 '+action+' child started', dict(kind='child', action=action,
                   pid=process.pid, request_id=(context or {}).get('request_id'),
                   interpreter=str(interpreter), cwd=str(project), arguments=command[1:],
                   started_at=started.isoformat()))
            for line in process.stdout:
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError('Non-object output')
                except ValueError:
                    event = dict(kind='producer_log', message=line.rstrip())
                events.append(event)
                events = events[-100:]
                report(event.get('message', event.get('error', 'Option 2 '+action)), event)
                if event.get('kind') == 'result' and event.get('action') == action:
                    result = event.get('result')
        finally:
            # Never leave an unobserved writer running while returning capacity.
            code = process.wait()
            process.stdout.close()
        if callback_error is not None:
            raise callback_error
        ended = datetime.now(timezone.utc)
        return dict(code=code, result=result, execution=dict(action=action, pid=process.pid,
            interpreter=str(interpreter), cwd=str(project), arguments=command[1:], exit_code=code,
            started_at=started.isoformat(), finished_at=ended.isoformat(),
            elapsed_seconds=(ended-started).total_seconds(), events=events))

    def execute(self, parameters, progress):
        token = request_id(parameters['request_id'])
        if parameters.get('execution_context') is not None:
            raise ValueError('Existing profile execution context requires review; never replay a writer')
        season = parameters['season']
        before = self.invoke('prepare', season, progress=progress)
        baseline = before.get('result') or {}
        generation = baseline.get('expected_previous_generation')
        if (before['code'] != 0 or baseline.get('season') != season or
                not isinstance(generation, str) or len(generation) != 64 or
                any(c not in '0123456789abcdef' for c in generation)):
            raise ValueError('No authenticated same-season profile baseline')
        now = datetime.now(timezone.utc)
        context = dict(request_id=token, operation_id=OPTION, season=season,
            expected_previous_generation=generation, acquisition_started_at=now.isoformat(),
            acquisition_deadline_at=(now+timedelta(hours=1)).isoformat())
        # Callback durably persists the full context BEFORE spawning the writer.
        progress('Option 2 request bound; starting live-only producer',
                 dict(kind='request_context', context=context))
        writer = self.invoke('execute', season, context, progress)
        # Always authenticate in a NEW child after the producer exits, even if its
        # final report failed. Neither exit zero nor the writer envelope is proof.
        proof = self.invoke('authenticate', season, context, progress)
        receipt = proof.get('result') or {}
        verified = proof['code'] == 0 and verified_receipt(receipt, context)
        return dict(execution_verified=verified, execution_state='completed' if verified else 'review_required',
            verification_state='verified' if verified else 'review_required', retry_safe=False,
            request_id=token, execution_context=context, receipt=receipt,
            committed_despite_producer_error=verified and writer['code'] != 0,
            error=None if verified else 'Profile completion does not authenticate; review retained request, child and producer evidence before any further writer',
            execution=dict(prepare=before['execution'], writer=writer['execution'], authentication=proof['execution']))
