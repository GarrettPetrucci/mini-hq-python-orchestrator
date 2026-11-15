"""Single-use, owner-bound Option 2 permission. Never enables general gates."""
import json
import secrets
import time
from . import profiles
from .store import utcnow

PREFIX='option2_acceptance:'
OWNER_KEYS=('session_id','pid','process','release_id','state_directory','loaded_code_id')


def owner_binding(owner):
    return {key:owner[key] for key in OWNER_KEYS}


class _Permit:
    def __init__(self,record):
        self.record=record
        self.token=secrets.token_hex(32)
        self.deadline=time.monotonic()+30


class ManualAcceptance:
    def __init__(self,controller,readiness):
        self.controller=controller;self.store=controller.store;self.readiness=readiness
        self._active=None;self._admitting=None;self._runs={};self.faulted=False
        # Persisted records are audit evidence only, never restart permissions.
        for row in self.store.rows('SELECT key,value FROM background_settings WHERE key LIKE ?', (PREFIX+'%',)):
            record=json.loads(row['value'])
            unfinished=(record.get('phase') in ('armed','consuming','admitted') or
                        record.get('phase')=='closed' and record.get('admission_outcome') in ('admitted','uncertain'))
            if unfinished and not record.get('finished_at'):
                self._save(dict(record,phase='review_required' if record.get('admission_outcome') in ('admitted','uncertain') else 'closed',
                    admission_closed_at=utcnow(),reason='Owner restarted; old permission is not restored',restart_review=True))

    def _save(self,record):
        try:
            self.store.set_setting(PREFIX+record['request_id'],record)
            self.store.event(dict(workflow='weekly_data',mode='authorization'),
                'Option 2 acceptance '+record['phase'],data=record)
        except Exception:
            self.faulted=True
            raise

    def _ready(self,expected):
        snapshot=self.readiness()
        if (not snapshot.get('ready') or not snapshot.get('instance_lock_owned') or
                not snapshot.get('gui_controller_attached') or not snapshot.get('owner')):
            raise PermissionError('Intended owner readiness is unverified')
        binding=owner_binding(snapshot['owner'])
        if binding!=expected:raise PermissionError('Stale or mismatched authenticated owner identity')
        return binding

    def arm(self,message):
        with self.controller.dispatch_lock:
            if self.faulted or self._active is not None:raise PermissionError('Acceptance control unavailable or already armed')
            binding=self._ready(message.get('expected_owner'))
            if message.get('approved') is not True or not isinstance(message.get('approval_reference'),str) or not message['approval_reference'].strip():
                raise PermissionError('Separate explicit approval and an audit reference are required')
            token=profiles.request_id(message.get('request_id'))
            if message.get('operation_id')!=profiles.OPTION or type(message.get('season')) is not int or message['season']!=2026:
                raise PermissionError('Acceptance is restricted to refresh_player_profiles season 2026')
            if (self.controller.operations[profiles.OPTION]['production_enabled'] is not False or
                self.store.setting(profiles.MANUAL_SETTING,False) is not False or
                self.store.setting(profiles.AUTOMATION_SETTING,False) is not False or profiles.UNATTENDED_ENABLED is not False):
                raise PermissionError('General Option 2 production gates must remain disabled')
            if self.store.setting(PREFIX+token) is not None:raise PermissionError('Authorization UUID already used; never re-arm it')
            for row in self.store.rows('SELECT value FROM background_settings WHERE key LIKE ?', (PREFIX+'%',)):
                if json.loads(row['value']).get('approval_reference')==message['approval_reference']:
                    raise PermissionError('Approval reference already used; a new UUID requires separate approval')
            for row in self.store.rows("SELECT parameters FROM runs WHERE operation_id=? AND mode='real'",(profiles.OPTION,)):
                if json.loads(row['parameters']).get('request_id')==token:raise PermissionError('Request UUID already has execution history')
            record=dict(schema_version=1,request_id=token,operation_id=profiles.OPTION,season=2026,
                owner=binding,approval_reference=message['approval_reference'],approved=True,phase='armed',
                armed_at=utcnow(),admission_outcome='not_submitted',general_gates_changed=False)
            permit=_Permit(record)
            try:self._save(record)
            except Exception:
                self._active=None
                raise
            self._active=permit
            return dict(token=permit.token,request_id=token,expires_in_seconds=30,owner=binding)

    def consume(self,message):
        with self.controller.dispatch_lock:
            permit=self._active
            if permit is None:raise PermissionError('No active acceptance authorization')
            try:
                if (not isinstance(message.get('token'),str) or not secrets.compare_digest(message['token'],permit.token) or
                    message.get('request_id')!=permit.record['request_id'] or message.get('operation_id')!=profiles.OPTION or
                    type(message.get('season')) is not int or message['season']!=2026 or message.get('production_confirmed') is not True):
                    raise PermissionError('Acceptance token/request/operation/season/confirmation mismatch')
                if time.monotonic()>permit.deadline:raise PermissionError('Acceptance authorization expired')
                self._ready(permit.record['owner'])
                permit.record=dict(permit.record,phase='consuming',consumed_at=utcnow(),admission_outcome='uncertain')
                self._save(permit.record)  # Intent is durable before Controller.submit.
                self._admitting=permit
                parameters=dict(season=2026,week=message['week'],request_id=permit.record['request_id'],
                    production_confirmed=True,manual_acceptance=self.binding(permit))
                rid=self.controller.submit(profiles.OPTION,'real',parameters,trigger='manual',_acceptance=permit)
                run=self.store.run(rid)
                if json.loads(run['parameters']).get('manual_acceptance')!=parameters['manual_acceptance']:
                    raise PermissionError('Season already has another active request; no second admission')
                permit.record=dict(permit.record,phase='admitted',admission_outcome='admitted',run_id=rid)
                self._save(permit.record)
                self._runs[rid]=permit
                return dict(run_id=rid,request_id=permit.record['request_id'],admission_closed=True)
            except Exception:
                # A partial HQ insertion is retained as a hold, with no run permit.
                for run in self.store.rows("SELECT * FROM runs WHERE operation_id=? AND mode='real' AND state='QUEUED'",(profiles.OPTION,)):
                    if json.loads(run['parameters']).get('manual_acceptance')==self.binding(permit):
                        self.store.transition(run['id'],'FAILED','HOLD: acceptance admission interrupted',
                            error='Inspect exact request; no automatic retry',result=dict(execution_verified=False,execution_state='review_required',retry_safe=False))
                raise
            finally:
                self._admitting=None
                self.close('Single-use admission finished or rejected')

    @staticmethod
    def binding(permit):
        r=permit.record
        return dict(request_id=r['request_id'],operation_id=r['operation_id'],season=r['season'],owner=r['owner'])

    def permits_admission(self,permit,parameters,trigger):
        return (permit is not None and permit is self._admitting and permit is self._active and
                trigger=='manual' and parameters.get('request_id')==permit.record['request_id'] and
                parameters.get('season')==2026 and parameters.get('manual_acceptance')==self.binding(permit))

    def permits_run(self,run,parameters):
        permit=self._runs.get(run['id'])
        snapshot=self.readiness() if permit is not None else {}
        return (permit is not None and snapshot.get('release_current') is True and
                snapshot.get('owner') is not None and owner_binding(snapshot['owner'])==permit.record['owner'] and
                run['trigger']=='manual' and
                parameters.get('manual_acceptance')==self.binding(permit) and
                parameters.get('request_id')==permit.record['request_id'] and parameters.get('season')==2026)

    def close(self,reason):
        # Revoke memory permission FIRST. No general setting or registry was changed,
        # so a failed audit write cannot leave a production gate enabled.
        with self.controller.dispatch_lock:
            permit,self._active=self._active,None
            if permit is None:return
            permit.record=dict(permit.record,phase='closed',admission_closed_at=utcnow(),reason=reason)
            try:self._save(permit.record)
            except Exception:
                self.faulted=True
                # The durable armed/consuming record remains evidence; never re-arm.
                # Already admitted run permission is deliberately not revoked/killed.

    def finish(self,run):
        with self.controller.dispatch_lock:
            permit=self._runs.pop(run['id'],None)
            if permit is None:return
            permit.record=dict(permit.record,phase='finished' if run['state']=='SUCCESS' else 'review_required',
                finished_at=utcnow(),run_state=run['state'],verification_state=run['verification_state'])
            try:self._save(permit.record)
            except Exception:self.faulted=True

    def status(self):
        return dict(protocol_version=1,armed=self._active is not None,faulted=self.faulted,
                    general_gates_changed=False,admitted_run_ids=list(self._runs))
