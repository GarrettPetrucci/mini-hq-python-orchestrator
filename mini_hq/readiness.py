"""Read-only production owner probe. Never launches/replaces a host or opens SQLite."""
import json
from datetime import datetime,timezone
from multiprocessing.connection import Client
from pathlib import Path
import secrets
from uuid import UUID
from .config import ROOT
from .owner import process_identity,pipe_server_pid,release_sources,release_id


def validate(reply, directory, peer_pid, challenge):
    owner=reply.get('owner') or {}
    if reply.get('challenge')!=challenge:raise ValueError('Owner did not echo the fresh challenge')
    if not reply.get('ready') or not reply.get('instance_lock_owned') or not reply.get('gui_controller_attached'):
        raise ValueError('Owner not ready: '+str(reply.get('reasons')))
    if owner.get('pid')!=peer_pid or owner.get('process')!=process_identity(peer_pid):
        raise ValueError('Authenticated pipe server and claimed OS process identity differ')
    if (Path(owner.get('project_root','')).resolve()!=ROOT.resolve() or
        Path(owner.get('state_directory','')).resolve()!=Path(directory).resolve() or
        Path(directory).resolve()!=(ROOT/'runtime').resolve() or
        Path(owner.get('executable','')).resolve()!=(ROOT/'.venv/Scripts/pythonw.exe').resolve()):
        raise ValueError('Owner project/runtime/interpreter identity mismatch')
    if UUID(owner.get('session_id','')).version!=4:raise ValueError('Invalid owner boot identity')
    if owner.get('release_id')!=release_id(release_sources()) or owner.get('loaded_code_matches_source') is not True:
        raise ValueError('Loaded owner release is not the reviewed disk release')
    if not isinstance(owner.get('loaded_callable_count'),int) or owner['loaded_callable_count']<1 or not owner.get('loaded_code_id'):
        raise ValueError('Loaded callable identity is unavailable')
    return reply


def probe(directory=ROOT/'runtime'):
    from .background import address
    directory=Path(directory).resolve()
    result=dict(ready=False,state_directory=str(directory),pid_file_authoritative=False,
                observed_at=datetime.now(timezone.utc).isoformat())
    try:
        challenge=secrets.token_hex(32)
        with Client(address(directory),family='AF_PIPE',authkey=(directory/'controller.key').read_bytes()) as connection:
            peer=pipe_server_pid(connection)
            connection.send_bytes(json.dumps(dict(command='readiness',challenge=challenge)).encode())
            if not connection.poll(10):raise TimeoutError('Authenticated owner readiness timed out')
            reply=json.loads(connection.recv_bytes(1024*1024))
            if reply.get('rpc_error'):raise ValueError('Owner lacks readiness protocol: '+reply['rpc_error'])
            result.update(validate(reply,directory,peer,challenge),authenticated_peer_pid=peer)
    except Exception as exc:result.update(error_type=type(exc).__name__,error=str(exc))
    return result


if __name__=='__main__':
    result=probe();print(json.dumps(result,indent=2))
    raise SystemExit(0 if result['ready'] else 1)
