"""Read-only owner/process/release evidence. No application startup or DB access."""
import ctypes
import ast
from ctypes import wintypes
import hashlib
import inspect
import json
import os
from pathlib import Path
import sys
import types
from uuid import uuid4
from .config import ROOT


def digest(value):
    return hashlib.sha256(value).hexdigest()


def release_sources():
    paths=list((ROOT/'mini_hq').glob('*.py'))+list((ROOT/'config').glob('*.json'))
    return {str(p.resolve()):digest(p.read_bytes()) for p in sorted(paths)}


def release_id(sources):
    return digest(json.dumps(sources,sort_keys=True).encode())


def _code_hash(code):
    def normalize(value):
        if isinstance(value,types.CodeType):
            return dict(bytecode=value.co_code.hex(),constants=[normalize(c) for c in value.co_consts],
                names=value.co_names,variables=value.co_varnames,free=value.co_freevars,cell=value.co_cellvars,
                name=value.co_qualname,args=value.co_argcount,positional=value.co_posonlyargcount,
                keyword=value.co_kwonlyargcount,locals=value.co_nlocals,stack=value.co_stacksize,
                flags=value.co_flags,exceptions=value.co_exceptiontable.hex())
        if isinstance(value,bytes):return dict(type='bytes',value=value.hex())
        if isinstance(value,tuple):return dict(type='tuple',value=[normalize(c) for c in value])
        if isinstance(value,frozenset):return dict(type='frozenset',value=sorted(json.dumps(normalize(c),sort_keys=True) for c in value))
        return dict(type=type(value).__name__,value=repr(value))
    # marshal includes mutable string-intern/reference flags after execution.
    # Hash stable code fields so running a function cannot change its identity.
    return digest(json.dumps(normalize(code),sort_keys=True,separators=(',',':')).encode())


def loaded_code():
    """Compare actual loaded callables with freshly compiled on-disk definitions."""
    hashes={};mismatch=[]
    for name,module in list(sys.modules.items()):
        path=getattr(module,'__file__',None)
        module_name=getattr(module,'__name__',name)
        if name=='__main__':name=getattr(getattr(module,'__spec__',None),'name','') or ''
        if not name.startswith('mini_hq.') or not path or not str(path).endswith('.py'):continue
        expected={};source_names=set()
        source=Path(path).read_bytes()
        for node in ast.parse(source).body:
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):source_names.add(node.name)
            elif isinstance(node,ast.ClassDef):
                source_names.update(node.name+'.'+child.name for child in node.body
                    if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef)))
        def collect(code):
            expected[code.co_qualname]=code
            for value in code.co_consts:
                if isinstance(value,types.CodeType):collect(value)
        collect(compile(source,str(path),'exec'))
        functions=[]
        for value in vars(module).values():
            if inspect.isfunction(value) and value.__module__==module_name:functions.append(value)
            elif inspect.isclass(value) and value.__module__==module_name:
                for member in vars(value).values():
                    if isinstance(member,(staticmethod,classmethod)):member=member.__func__
                    if isinstance(member,property):member=member.fget
                    if inspect.isfunction(member):functions.append(member)
        actual_names={function.__qualname__ for function in functions}
        mismatch.extend(name+':missing:'+key for key in sorted(source_names-actual_names))
        for function in functions:
            key=name+':'+function.__qualname__
            hashes[key]=_code_hash(function.__code__)
            reference=expected.get(function.__qualname__)
            # dataclass-generated methods are runtime-hashed, not incorrectly
            # presented as code directly compiled from a source function body.
            if function.__qualname__ in source_names and (reference is None or hashes[key]!=_code_hash(reference)):
                mismatch.append(key)
    return dict(callables=hashes,mismatches=mismatch)


def process_identity(pid):
    """OS image, creation clock and session distinguish PID reuse; never terminate."""
    if sys.platform!='win32':raise OSError('Production owner verification requires Windows process APIs')
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
    kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
    kernel.ProcessIdToSessionId.argtypes=[wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
    handle=kernel.OpenProcess(0x1000,False,pid)
    if not handle:raise ctypes.WinError(ctypes.get_last_error())
    try:
        times=[wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle,*[ctypes.byref(t) for t in times]):raise ctypes.WinError(ctypes.get_last_error())
        size=wintypes.DWORD(32768);image=ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle,0,image,ctypes.byref(size)):raise ctypes.WinError(ctypes.get_last_error())
        session=wintypes.DWORD()
        if not kernel.ProcessIdToSessionId(pid,ctypes.byref(session)):raise ctypes.WinError(ctypes.get_last_error())
        return dict(pid=pid,created_ticks=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime,
                    image=str(Path(image.value).resolve()),windows_session=session.value)
    finally:kernel.CloseHandle(handle)


def pipe_server_pid(connection):
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetNamedPipeServerProcessId.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.ULONG)]
    value=wintypes.ULONG()
    if not kernel.GetNamedPipeServerProcessId(connection.fileno(),ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return value.value


class OwnerIdentity:
    def __init__(self,host,instance_lock):
        self.host=host;self.lock=instance_lock;self.error=None
        self.identity=None
        try:
            code=loaded_code()
            sources=release_sources()
            self.identity=dict(schema_version=1,session_id=uuid4().hex,pid=os.getpid(),
                process=process_identity(os.getpid()),executable=str(Path(sys.executable).resolve()),
                project_root=str(ROOT.resolve()),state_directory=str(host.store.directory.resolve()),
                release_id=release_id(sources),sources=sources,loaded_code_id=release_id(code['callables']),
                loaded_callable_count=len(code['callables']),loaded_code_matches_source=True)
        except Exception as exc:self.error=str(exc)

    def snapshot(self):
        h=self.host;reasons=[];release_current=False
        if self.error:reasons.append(self.error)
        lock_ok=bool(self.lock and self.lock.owned(h.store.directory))
        attached=(h.application.controller is h.controller and h.application.store is h.store and
                  h.controller.store is h.store and h.application.root is h.root)
        if not lock_ok:reasons.append('Production instance lock ownership is unverified')
        if not attached:reasons.append('GUI/controller/store are not attached to the same owner')
        if self.identity:
            try:
                release_current=release_id(release_sources())==self.identity['release_id']
                if not release_current:reasons.append('Disk release changed since owner identity capture')
                if Path(self.identity['executable'])!=(ROOT/'.venv/Scripts/pythonw.exe').resolve():reasons.append('Owner is not the intended HQ pythonw interpreter')
                if Path(self.identity['state_directory'])!=(ROOT/'runtime').resolve():reasons.append('Owner is not the production runtime directory')
            except Exception as exc:reasons.append(str(exc))
        if not h.ready or h.closed or h.exiting:reasons.append('Host is not ready for new acceptance')
        if not h.controller.accepting or h.controller.draining:reasons.append('Controller admission is closed/draining')
        if not h.controller.thread or not h.controller.thread.is_alive():reasons.append('Controller thread is not alive')
        return dict(owner=self.identity,ready=not reasons,reasons=reasons,instance_lock_owned=lock_ok,
                    gui_controller_attached=attached,accepting=h.controller.accepting,draining=h.controller.draining,
                    office_visible=h.visible,release_current=release_current)
