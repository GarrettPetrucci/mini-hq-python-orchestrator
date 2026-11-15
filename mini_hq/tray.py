"""Small native Windows tray host; callbacks enqueue commands for Tk's thread.

No toast/balloon notification flags are used. A dedicated message window handles
Explorer restart (TaskbarCreated) and removes its icon during orderly shutdown.
"""
import ctypes as c
from ctypes import wintypes as w
import threading


class Tray:
    COMMANDS={1:'open',2:'operations',3:'pause_toggle',4:'startup_toggle',5:'exit'}

    def __init__(self,enqueue):
        self.enqueue=enqueue
        self.ready=threading.Event()
        self.error=None
        self.hwnd=None
        self.is_paused=lambda:False
        self.thread=threading.Thread(target=self._run,name='mini-hq-tray',daemon=True)

    def start(self):
        self.thread.start()
        if not self.ready.wait(5):
            raise RuntimeError('Tray message window did not initialize')
        if self.error:
            raise RuntimeError(self.error)

    def stop(self):
        if self.hwnd:
            self.user.PostMessageW(self.hwnd,0x0010,0,0)
        self.thread.join(timeout=3)

    def _run(self):
        try:
            self._message_loop()
        except Exception as exc:
            self.error=str(exc)
            self.ready.set()

    def _message_loop(self):
        user=c.WinDLL('user32',use_last_error=True)
        self.user=user
        shell=c.WinDLL('shell32',use_last_error=True)
        kernel=c.WinDLL('kernel32',use_last_error=True)
        result_type=c.c_ssize_t
        proc=c.WINFUNCTYPE(result_type,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
        class WNDCLASS(c.Structure):
            _fields_=[('style',w.UINT),('proc',proc),('clsExtra',c.c_int),('wndExtra',c.c_int),
                ('instance',w.HINSTANCE),('icon',w.HICON),('cursor',w.HANDLE),('background',w.HBRUSH),
                ('menu',w.LPCWSTR),('name',w.LPCWSTR)]
        class GUID(c.Structure):
            _fields_=[('a',w.DWORD),('b',w.WORD),('c',w.WORD),('d',c.c_ubyte*8)]
        class ICON(c.Structure):
            _fields_=[('size',w.DWORD),('hwnd',w.HWND),('id',w.UINT),('flags',w.UINT),
                ('callback',w.UINT),('icon',w.HICON),('tip',w.WCHAR*128),('state',w.DWORD),
                ('mask',w.DWORD),('info',w.WCHAR*256),('version',w.UINT),('title',w.WCHAR*64),
                ('infoFlags',w.DWORD),('guid',GUID),('balloon',w.HICON)]
        kernel.GetModuleHandleW.restype=w.HMODULE
        user.CreateWindowExW.restype=w.HWND
        user.CreateWindowExW.argtypes=[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,c.c_void_p]
        user.DefWindowProcW.restype=result_type
        user.DefWindowProcW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM]
        user.LoadIconW.restype=w.HICON
        user.LoadIconW.argtypes=[w.HINSTANCE,c.c_void_p]
        user.CreatePopupMenu.restype=w.HMENU
        user.AppendMenuW.argtypes=[w.HMENU,w.UINT,c.c_size_t,w.LPCWSTR]
        user.TrackPopupMenu.argtypes=[w.HMENU,w.UINT,c.c_int,c.c_int,c.c_int,w.HWND,c.c_void_p]
        user.DestroyMenu.argtypes=[w.HMENU]
        user.SetForegroundWindow.argtypes=[w.HWND]
        user.PostMessageW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM]
        user.DestroyWindow.argtypes=[w.HWND]
        user.UnregisterClassW.argtypes=[w.LPCWSTR,w.HINSTANCE]
        user.DispatchMessageW.argtypes=[c.POINTER(w.MSG)]
        user.DispatchMessageW.restype=result_type
        shell.Shell_NotifyIconW.argtypes=[w.DWORD,c.POINTER(ICON)]
        taskbar=user.RegisterWindowMessageW('TaskbarCreated')
        self.icon_data=ICON()

        def add_icon():
            return shell.Shell_NotifyIconW(0,c.byref(self.icon_data))

        @proc
        def callback(hwnd,msg,wp,lp):
            if msg==0x0011:  # WM_QUERYENDSESSION: request drain, never veto Windows shutdown.
                self.enqueue('exit'); return 1
            if msg==0x0016 and wp:
                self.enqueue('exit'); return 0
            if msg==0x8001:
                if lp in (0x0203,0x0202):
                    self.enqueue('open')
                elif lp==0x0205:
                    menu=user.CreatePopupMenu()
                    for command,label in [(1,'Open Mini HQ'),(2,'View running operations'),
                        (3,'Resume automatic scheduling (paused)' if self.is_paused() else 'Pause automatic scheduling'),(4,'Start with Windows settings'),(5,'Exit Mini HQ (drain running work)')]:
                        user.AppendMenuW(menu,0,command,label)
                    point=w.POINT(); user.GetCursorPos(c.byref(point))
                    user.SetForegroundWindow(hwnd)
                    command=user.TrackPopupMenu(menu,0x100|0x2,point.x,point.y,0,hwnd,None)
                    user.DestroyMenu(menu)
                    if command in self.COMMANDS:
                        self.enqueue(self.COMMANDS[command])
                    user.PostMessageW(hwnd,0,0,0)
                return 0
            if msg==taskbar:
                add_icon(); return 0
            if msg==0x0010:
                shell.Shell_NotifyIconW(2,c.byref(self.icon_data))
                user.DestroyWindow(hwnd); return 0
            if msg==0x0002:
                user.PostQuitMessage(0); return 0
            return user.DefWindowProcW(hwnd,msg,wp,lp)

        self.callback=callback
        name='MiniHQTray'+str(threading.get_ident())
        instance=kernel.GetModuleHandleW(None)
        wc=WNDCLASS(); wc.proc=callback; wc.instance=instance; wc.name=name
        if not user.RegisterClassW(c.byref(wc)):
            raise c.WinError(c.get_last_error())
        self.hwnd=user.CreateWindowExW(0,name,'Mini HQ Background',0,0,0,0,0,None,None,instance,None)
        if not self.hwnd:
            raise c.WinError(c.get_last_error())
        data=self.icon_data
        data.size=c.sizeof(ICON); data.hwnd=self.hwnd; data.id=1
        data.flags=1|2|4; data.callback=0x8001
        data.icon=user.LoadIconW(None,32512); data.tip='Mini HQ - background controller'
        if not add_icon():
            raise RuntimeError('Windows rejected the Mini HQ tray icon')
        self.ready.set()
        msg=w.MSG()
        while user.GetMessageW(c.byref(msg),None,0,0)>0:
            user.TranslateMessage(c.byref(msg)); user.DispatchMessageW(c.byref(msg))
        self.hwnd=None
        user.UnregisterClassW(name,instance)
