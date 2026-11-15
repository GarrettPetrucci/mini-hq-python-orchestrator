"""Explicit future one-request IPC client. Importing this module grants nothing.

Use only after separate user approval and fresh read-only production baselines.
No command-line auto-enable route, producer shortcut, Store or Controller exists here.
"""
import json
from multiprocessing.connection import Client
from pathlib import Path
from .config import ROOT
from .acceptance import owner_binding
from .owner import pipe_server_pid,process_identity
from .readiness import probe


class ManualAcceptanceSession:
    def __init__(self,*,expected_owner,request_id,approval_reference,approved=False):
        self.directory=ROOT/'runtime'
        self.message=dict(command='option2_acceptance',expected_owner=expected_owner,request_id=request_id,
            operation_id='refresh_player_profiles',season=2026,approval_reference=approval_reference,approved=approved)
        self.connection=None;self.armed=None;self.attempted=False;self.closed=False

    def _receive(self):
        if not self.connection.poll(10):raise TimeoutError('Owner response unavailable; inspect the exact UUID, never blindly retry')
        value=json.loads(self.connection.recv_bytes(1024*1024))
        if value.get('rpc_error'):raise PermissionError(value['rpc_error'])
        return value

    def __enter__(self):
        if self.message['approved'] is not True:raise PermissionError('Separate explicit approval is required before use')
        ready=probe(self.directory)
        if not ready['ready'] or not ready.get('acceptance_control',{}).get('available') or ready['acceptance_control'].get('faulted'):
            raise PermissionError('Intended owner/control is unavailable: '+str(ready))
        expected=self.message['expected_owner']
        if owner_binding(ready['owner'])!=expected:raise PermissionError('Approval targets a different owner session/release')
        from .background import address
        connection=Client(address(self.directory),family='AF_PIPE',authkey=(self.directory/'controller.key').read_bytes())
        self.connection=connection
        try:
            peer=pipe_server_pid(connection)
            if peer!=expected['pid'] or process_identity(peer)!=expected['process']:
                raise PermissionError('New authenticated connection targets a different OS owner')
            connection.send_bytes(json.dumps(self.message).encode())
            reply=self._receive()
            self.armed=reply['armed']
            if self.armed['owner']!=expected or self.armed['request_id']!=self.message['request_id']:
                raise PermissionError('Owner returned a mismatched acceptance authorization')
            return self
        except Exception:
            connection.close();self.closed=True
            raise

    def submit(self,*,week):
        if self.closed or self.attempted or self.armed is None:raise PermissionError('Acceptance session cannot submit again')
        self.attempted=True  # No automatic resend even if the acknowledgment is lost.
        payload=dict(action='submit',token=self.armed['token'],request_id=self.message['request_id'],
            operation_id=self.message['operation_id'],season=2026,production_confirmed=True,week=week)
        try:
            self.connection.send_bytes(json.dumps(payload).encode())
            return self._receive()
        finally:
            self.connection.close();self.closed=True

    def cancel(self):
        if self.closed:return
        try:
            self.connection.send_bytes(json.dumps(dict(action='cancel')).encode())
            return self._receive()
        finally:
            self.connection.close();self.closed=True

    def __exit__(self,*_):
        if not self.closed:
            try:self.cancel()
            finally:
                if self.connection:self.connection.close()
                self.closed=True
