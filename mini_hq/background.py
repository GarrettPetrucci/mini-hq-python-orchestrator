"""One owner process: controller, optional office and native tray share a Store.

Secondary launches send bounded JSON over an authenticated Windows named pipe.
They never instantiate a Store/Controller or run recovery/scheduling themselves.
"""
import hashlib
import json
import os
from multiprocessing.connection import Listener,Client
from multiprocessing import AuthenticationError
from pathlib import Path
import queue
import secrets
import threading
import time
from .config import ROOT


def address(directory):
    digest=hashlib.sha256(str(Path(directory).resolve()).casefold().encode()).hexdigest()[:24]
    return r'\\.\pipe\MiniHQ-'+digest


def request(directory,command,**values):
    auth=(Path(directory)/'controller.key').read_bytes()
    with Client(address(directory),family='AF_PIPE',authkey=auth) as connection:
        connection.send_bytes(json.dumps(dict(command=command,**values)).encode())
        if not connection.poll(10):
            raise TimeoutError('Mini HQ controller did not respond')
        reply=json.loads(connection.recv_bytes(1024*1024))
    if 'rpc_error' in reply:
        raise RuntimeError(reply['rpc_error'])
    return reply


class BackgroundHost:
    def __init__(self,root,application,controller,store,tray_factory=None,owner_lock=None):
        self.root,self.application,self.controller,self.store=root,application,controller,store
        self.commands=queue.Queue()
        self.exiting=False
        self.closed=False
        self.visible=True
        self.ready=False
        self.poll_callback=None
        from .tray import Tray
        self.tray=(tray_factory or Tray)(self.commands.put)
        self.tray.is_paused=lambda:self.controller.paused
        self.startup_window=None
        self.owner_identity=None;self.acceptance_error=None
        if owner_lock is not None:
            from .owner import OwnerIdentity
            self.owner_identity=OwnerIdentity(self,owner_lock)

    def start(self,hidden=False):
        self.tray.start()  # Never hide the only usable window if tray failed.
        self.root.protocol('WM_DELETE_WINDOW',self.hide)
        self.application.background_host=self
        import tkinter as tk
        menu=tk.Menu(self.root)
        controls=tk.Menu(menu,tearoff=False)
        for title,callback in [('Hide to tray',self.hide),('Operations',self.application.open_dashboard),
            ('Pause / Resume schedules',lambda:self.controller.pause_scheduling(not self.controller.paused)),
            ('Start with Windows...',self.open_startup),('Exit Mini HQ (drain)',self.exit)]:
            controls.add_command(label=title,command=callback)
        menu.add_cascade(label='Mini HQ',menu=controls)
        self.root.config(menu=menu)
        self._listen()
        self.controller.start()
        if hidden:
            self.hide()
        self.ready=True
        self.poll_callback=self.root.after(150,self.poll)

    def hide(self):
        self.visible=False
        import tkinter as tk
        for window in self.root.winfo_children():
            if isinstance(window,tk.Toplevel) and window.winfo_exists():
                window.withdraw()
        self.root.withdraw()

    def open(self):
        self.visible=True
        self.root.deiconify()
        self.root.lift()
        self.application.npc_last_tick=time.monotonic()
        self.application.render(force=True)

    def exit(self):
        if not self.exiting:
            self.exiting=True
            self.controller.begin_drain()
            self.store.event({},'Exit requested: drain running work; retain pending queue')

    def poll(self):
        self.poll_callback=None
        if self.closed:
            return
        while not self.commands.empty():
            command=self.commands.get_nowait()
            if command=='open':
                self.open()
            elif command=='hide':
                self.hide()
            elif command=='operations':
                self.open(); self.application.open_dashboard()
            elif command=='pause_toggle':
                self.controller.pause_scheduling(not self.controller.paused)
            elif command=='startup_toggle':
                self.open_startup()
            elif command=='exit':
                self.exit()
        if self.exiting and self.controller.drained():
            self.closed=True
            self.tray.stop()
            self.application.close()
            return
        self.poll_callback=self.root.after(150,self.poll)

    def open_startup(self):
        import tkinter as tk
        from tkinter import ttk,messagebox
        from .startup import StartupManager
        self.open()
        if self.startup_window and self.startup_window.winfo_exists():
            self.startup_window.deiconify(); self.startup_window.lift(); return
        window=self.startup_window=tk.Toplevel(self.root)
        window.title('Mini HQ - Start with Windows')
        window.geometry('650x230')
        manager=StartupManager()
        status=tk.StringVar(value='Reading Windows Task Scheduler...')
        ttk.Label(window,textvariable=status,wraplength=610).pack(padx=16,pady=16)
        ttk.Label(window,text='Launches the windowless background host at sign-in. Only separately enabled Option 1 automation may run.',wraplength=610).pack()
        def refresh():
            try:
                state=manager.status()
                status.set(f"{manager.name}\nEnabled: {state['enabled']} | Verified configuration: {state['verified']}")
            except Exception as exc:
                status.set('Status unavailable: '+str(exc))
        def change(enabled):
            try:
                manager.set_enabled(enabled)
                refresh()
            except Exception as exc:
                messagebox.showerror('Windows startup',str(exc),parent=window)
        ttk.Button(window,text='Enable Start with Windows',command=lambda:change(True)).pack(pady=5)
        ttk.Button(window,text='Disable Start with Windows',command=lambda:change(False)).pack(pady=5)
        refresh()

    def _listen(self):
        key=secrets.token_bytes(32)
        (self.store.directory/'controller.key').write_bytes(key)
        self.listener=Listener(address(self.store.directory),family='AF_PIPE',authkey=key)
        def serve():
            while not self.closed:
                try:
                    with self.listener.accept() as connection:
                        if not connection.poll(5):
                            continue
                        try:
                            message=json.loads(connection.recv_bytes(65536))
                            reply=(self.acceptance_session(connection,message) if message.get('command')=='option2_acceptance'
                                   else self.handle(message))
                        except Exception as exc:
                            reply={'rpc_error':str(exc)}
                        connection.send_bytes(json.dumps(reply).encode())
                except (EOFError,OSError,AuthenticationError):
                    if self.closed:
                        break
        self.ipc_thread=threading.Thread(target=serve,name='mini-hq-commands',daemon=True)
        self.ipc_thread.start()

    def readiness(self,challenge=None):
        result=(self.owner_identity.snapshot() if self.owner_identity else
                dict(ready=False,owner=None,reasons=['Owner attestation requires the held instance lock']))
        control=self.controller.manual_acceptance
        result.update(challenge=challenge,acceptance_control=dict(available=control is not None,
            error=self.acceptance_error,**(control.status() if control else {})))
        return result

    def acceptance_session(self,connection,message):
        control=self.controller.manual_acceptance
        if control is None:raise PermissionError('Owner-controlled acceptance is unavailable')
        try:
            armed=control.arm(message)
            connection.send_bytes(json.dumps(dict(armed=armed)).encode())
            if not connection.poll(30):raise TimeoutError('Acceptance connection expired before submission')
            follow=json.loads(connection.recv_bytes(65536))
            if follow.get('action')=='cancel':
                return dict(cancelled=True,request_id=armed['request_id'])
            if follow.get('action')!='submit':raise ValueError('Expected explicit submit or cancel')
            return control.consume(follow)
        finally:
            control.close('Acceptance IPC session closed; admitted child is not cancelled')

    def handle(self,message):
        command=message.get('command')
        if command=='readiness':
            return self.readiness(message.get('challenge'))
        if command in ('open','hide','operations','exit','pause_toggle','startup_toggle'):
            self.commands.put(command)
            return {'accepted':True}
        if command=='pause':
            self.controller.pause_scheduling(bool(message['paused']))
            return {'paused':self.controller.paused}
        if command=='status':
            return dict(accepting=self.controller.accepting,draining=self.controller.draining,
                paused=self.controller.paused,runs=self.store.recent(50),problems=self.store.problems(),
                pid=os.getpid(),ready=self.ready,office_visible=self.visible,tray_running=self.tray.thread.is_alive(),tray_hwnd=self.tray.hwnd,
                option1_automation=self.controller.weekly_automation_status())
        if command=='configure_option1_automation':
            return self.controller.set_weekly_automation(message['enabled'])
        if command=='data_automation_status':
            return self.controller.data_automation_status(message['operation'])
        if command=='configure_data_automation':
            return self.controller.set_data_automation(message['operation'],message['enabled'],message.get('approval_reference'))
        if command=='submit':
            return {'run_id':self.controller.submit(message['operation'],message['mode'],message['parameters'])}
        if command=='run':
            return self.store.run(int(message['run_id']))
        raise ValueError('Unknown background command')

    def cleanup(self):
        if self.controller.manual_acceptance:
            self.controller.manual_acceptance.close('Host cleanup; no new acceptance admission')
        self.closed=True
        if self.poll_callback:
            try:
                self.root.after_cancel(self.poll_callback)
            except Exception:
                pass
            self.poll_callback=None
        if hasattr(self,'listener'):
            self.listener.close()
        if self.tray.thread.is_alive():
            self.tray.stop()
