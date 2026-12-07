"""Zero-dependency Windows System Tray icon and native balloon notifications."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
from typing import Callable

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAY = WM_USER + 20
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
MF_CHECKED = 0x0008
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
IDI_APPLICATION = 32512

ID_OPEN_UI = 1001
ID_PUSH_CLIP = 1002
ID_OPEN_DIR = 1003
ID_TOGGLE_DRAG = 1004
ID_TOGGLE_AUTOSTART = 1005
ID_TOGGLE_AUTOCLIP = 1006
ID_TOGGLE_AUTOOPEN = 1007
ID_QUIT = 1009


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class TrayIcon:
    """Background Win32 system tray icon running on its own message-loop thread."""

    def __init__(
        self,
        tooltip: str,
        on_open_ui: Callable[[], None],
        on_push_clipboard: Callable[[], None],
        on_open_receive_dir: Callable[[], None],
        get_drag_enabled: Callable[[], bool],
        on_toggle_drag: Callable[[], None],
        get_autostart: Callable[[], bool],
        on_toggle_autostart: Callable[[], None],
        on_quit: Callable[[], None],
        get_auto_push_clip: Callable[[], bool] | None = None,
        on_toggle_auto_push_clip: Callable[[], None] | None = None,
        get_auto_open: Callable[[], bool] | None = None,
        on_toggle_auto_open: Callable[[], None] | None = None,
        get_update_label: Callable[[], str] | None = None,
    ) -> None:
        self._tooltip = tooltip[:127]
        self._on_open_ui = on_open_ui
        self._on_push_clipboard = on_push_clipboard
        self._on_open_receive_dir = on_open_receive_dir
        self._get_drag_enabled = get_drag_enabled
        self._on_toggle_drag = on_toggle_drag
        self._get_autostart = get_autostart
        self._on_toggle_autostart = on_toggle_autostart
        self._on_quit = on_quit
        self._get_auto_push_clip = get_auto_push_clip
        self._on_toggle_auto_push_clip = on_toggle_auto_push_clip
        self._get_auto_open = get_auto_open
        self._on_toggle_auto_open = on_toggle_auto_open
        self._get_update_label = get_update_label
        self._hwnd = 0
        self._nid = None
        self._wndproc_ref = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if sys.platform != "win32":
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="WirelessUP-Tray")
        self._thread.start()

    def stop(self) -> None:
        if sys.platform != "win32" or not self._hwnd:
            return
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u32.PostMessageW(self._hwnd, WM_DESTROY, 0, 0)

    def notify(self, title: str, message: str) -> None:
        if sys.platform != "win32" or not self._hwnd or self._nid is None:
            return
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title[:63]
        nid.szInfo = message[:255]
        nid.dwInfoFlags = NIIF_INFO
        s32 = ctypes.WinDLL("shell32", use_last_error=True)
        s32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        s32.Shell_NotifyIconW.restype = wintypes.BOOL
        s32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        user32.LoadIconW.restype = wintypes.HICON
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.CreatePopupMenu.argtypes = []
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyMenu.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
        ]
        user32.TrackPopupMenu.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        hinst = kernel32.GetModuleHandleW(None)
        class_name = "WirelessUPTrayHost"

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAY:
                ev = lparam & 0xFFFF
                if ev == WM_LBUTTONDBLCLK:
                    self._on_open_ui()
                elif ev == WM_RBUTTONUP:
                    self._show_menu(user32, hwnd)
                return 0
            if msg == WM_COMMAND:
                cmd = wparam & 0xFFFF
                if cmd == ID_OPEN_UI:
                    self._on_open_ui()
                elif cmd == ID_PUSH_CLIP:
                    self._on_push_clipboard()
                elif cmd == ID_OPEN_DIR:
                    self._on_open_receive_dir()
                elif cmd == ID_TOGGLE_DRAG:
                    self._on_toggle_drag()
                elif cmd == ID_TOGGLE_AUTOSTART:
                    self._on_toggle_autostart()
                elif cmd == ID_TOGGLE_AUTOCLIP and callable(self._on_toggle_auto_push_clip):
                    self._on_toggle_auto_push_clip()
                elif cmd == ID_TOGGLE_AUTOOPEN and callable(self._on_toggle_auto_open):
                    self._on_toggle_auto_open()
                elif cmd == ID_QUIT:
                    self._on_quit()
                    user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                if self._nid is not None:
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    self._nid = None
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wndproc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p).value
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self._hwnd = user32.CreateWindowExW(0, class_name, "WirelessUP", 0, 0, 0, 0, 0, 0, 0, hinst, None)
        if not self._hwnd:
            return

        hicon = user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = hicon
        nid.szTip = self._tooltip
        self._nid = nid
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _show_menu(self, user32, hwnd: int) -> None:
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            upd_lbl = self._get_update_label() if callable(self._get_update_label) else ""
            if upd_lbl:
                user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN_UI, upd_lbl)
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN_UI, "Open Dashboard / QR")
            user32.AppendMenuW(hmenu, MF_STRING, ID_PUSH_CLIP, "Send PC Clipboard / Screenshot")
            user32.AppendMenuW(hmenu, MF_STRING, ID_OPEN_DIR, "Open Incoming Folder")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            if callable(self._get_auto_push_clip):
                ac_flags = MF_STRING | (MF_CHECKED if self._get_auto_push_clip() else 0)
                user32.AppendMenuW(hmenu, ac_flags, ID_TOGGLE_AUTOCLIP, "Auto-Sync Clipboard (Text/Image)")
            if callable(self._get_auto_open):
                ao_flags = MF_STRING | (MF_CHECKED if self._get_auto_open() else 0)
                user32.AppendMenuW(hmenu, ao_flags, ID_TOGGLE_AUTOOPEN, "Auto-Open Received Files")
            drag_flags = MF_STRING | (MF_CHECKED if self._get_drag_enabled() else 0)
            user32.AppendMenuW(hmenu, drag_flags, ID_TOGGLE_DRAG, "Ctrl+Drag Drop Ring")
            auto_flags = MF_STRING | (MF_CHECKED if self._get_autostart() else 0)
            user32.AppendMenuW(hmenu, auto_flags, ID_TOGGLE_AUTOSTART, "Start with Windows")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, ID_QUIT, "Quit")

            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            user32.TrackPopupMenu(hmenu, TPM_LEFTALIGN | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
        finally:
            user32.DestroyMenu(hmenu)
