"""Native Windows notification-area icon; callbacks are passed to Tk by queue."""
import os, threading, queue
from pathlib import Path

class Tray:
    def __init__(self, icon):
        self.icon=str(Path(icon).resolve()); self.events=queue.Queue(); self.ready=threading.Event(); self.ok=False; self.hwnd=None
        self.thread=None
        if os.name=='nt':
            self.thread=threading.Thread(target=self._run,daemon=True);self.thread.start()
        else:self.ready.set()
    def _run(self):
        try:self._windows()
        except Exception as e:self.events.put(('error',str(e)))
        finally:self.ok=False;self.ready.set()
    def stop(self):
        if self.hwnd:
            import ctypes
            from ctypes import wintypes as W
            post=ctypes.windll.user32.PostMessageW
            post.argtypes=[W.HWND,W.UINT,ctypes.c_size_t,ctypes.c_ssize_t];post.restype=W.BOOL
            post(self.hwnd,0x10,0,0)
            if self.thread:self.thread.join(timeout=.5)
    def _windows(self):
        import ctypes as C
        from ctypes import wintypes as W
        u=C.windll.user32;s=C.windll.shell32;k=C.windll.kernel32
        L=C.c_ssize_t; P=C.c_size_t
        Proc=C.WINFUNCTYPE(L,W.HWND,W.UINT,P,L)
        class WC(C.Structure):
            _fields_=[('style',W.UINT),('proc',Proc),('cls',C.c_int),('extra',C.c_int),('instance',W.HINSTANCE),('icon',W.HICON),('cursor',W.HANDLE),('brush',W.HBRUSH),('menu',W.LPCWSTR),('name',W.LPCWSTR)]
        class NID(C.Structure):
            _fields_=[('size',W.DWORD),('hwnd',W.HWND),('id',W.UINT),('flags',W.UINT),('callback',W.UINT),('icon',W.HICON),('tip',W.WCHAR*128),('state',W.DWORD),('mask',W.DWORD),('info',W.WCHAR*256),('version',W.UINT),('title',W.WCHAR*64),('infoflags',W.DWORD),('guid',C.c_byte*16),('balloon',W.HICON)]
        def bind(lib,name,rest,args):
            f=getattr(lib,name);f.restype=rest;f.argtypes=args;return f
        instance=bind(k,'GetModuleHandleW',W.HMODULE,[W.LPCWSTR])(None)
        default=bind(u,'DefWindowProcW',L,[W.HWND,W.UINT,P,L]); create=bind(u,'CreateWindowExW',W.HWND,[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,W.LPVOID]); load=bind(u,'LoadImageW',W.HANDLE,[W.HINSTANCE,W.LPCWSTR,W.UINT,C.c_int,C.c_int,W.UINT]); notify=bind(s,'Shell_NotifyIconW',W.BOOL,[W.DWORD,C.POINTER(NID)]); menucreate=bind(u,'CreatePopupMenu',W.HMENU,[]); append=bind(u,'AppendMenuW',W.BOOL,[W.HMENU,W.UINT,P,W.LPCWSTR]); track=bind(u,'TrackPopupMenu',W.BOOL,[W.HMENU,W.UINT,C.c_int,C.c_int,C.c_int,W.HWND,W.LPVOID]); destroy_menu=bind(u,'DestroyMenu',W.BOOL,[W.HMENU]); foreground=bind(u,'SetForegroundWindow',W.BOOL,[W.HWND]); destroy=bind(u,'DestroyWindow',W.BOOL,[W.HWND]); post=bind(u,'PostMessageW',W.BOOL,[W.HWND,W.UINT,P,L]); destroy_icon=bind(u,'DestroyIcon',W.BOOL,[W.HICON]); taskbar=bind(u,'RegisterWindowMessageW',W.UINT,[W.LPCWSTR])('TaskbarCreated')
        ico=load(None,self.icon,1,0,0,0x10|0x40)
        if not ico:raise OSError('Could not load tray icon')
        nid=NID();nid.size=C.sizeof(nid);nid.id=1;nid.flags=7;nid.callback=0x8001;nid.icon=ico;nid.tip='Harlo H15 Monitor'
        @Proc
        def proc(hwnd,msg,wp,lp):
            if msg==0x8001:
                if lp==0x203:self.events.put(('show',None))
                elif lp in (0x205,0x7b):
                    pt=W.POINT();u.GetCursorPos(C.byref(pt));m=menucreate()
                    for i,label in enumerate(('Open Harlo H15 Monitor','Settings','Alerts','Exit'),1):append(m,0,i,label)
                    foreground(hwnd);cmd=track(m,0x100|2,pt.x,pt.y,0,hwnd,None);destroy_menu(m);post(hwnd,0,0,0)
                    if cmd in (1,2,3,4):self.events.put((('show','settings','alerts','exit')[cmd-1],None))
                return 0
            if msg==taskbar:self.ok=bool(notify(0,C.byref(nid)));return 0
            if msg==0x10:destroy(hwnd);return 0
            if msg==2:notify(2,C.byref(nid));u.PostQuitMessage(0);return 0
            return default(hwnd,msg,wp,lp)
        name='HarloH15Tray'+str(os.getpid());wc=WC();wc.proc=proc;wc.instance=instance;wc.name=name
        if not bind(u,'RegisterClassW',W.ATOM,[C.POINTER(WC)])(C.byref(wc)):raise OSError('Tray window class failed')
        hwnd=create(0,name,name,0,0,0,0,0,None,None,instance,None);self.hwnd=hwnd
        if not hwnd:raise OSError('Tray window creation failed')
        nid.hwnd=hwnd;self.ok=bool(notify(0,C.byref(nid)));self.ready.set()
        if not self.ok:destroy(hwnd);destroy_icon(ico);return
        msg=W.MSG();get=bind(u,'GetMessageW',C.c_int,[C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT]);dispatch=bind(u,'DispatchMessageW',L,[C.POINTER(W.MSG)])
        while get(C.byref(msg),None,0,0)>0:u.TranslateMessage(C.byref(msg));dispatch(C.byref(msg))
        self.hwnd=None;destroy_icon(ico)
