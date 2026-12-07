"""Filee-style Ctrl+Drag gesture detector, Win32 OLE IDropTarget, and 60 FPS GDI+ Drop Ring."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import drop_ring_gfx
import win_native

SLICES = drop_ring_gfx.SLICES
INNER_RADIUS = int(drop_ring_gfx.INNER_RADIUS)
OUTER_RADIUS = int(drop_ring_gfx.OUTER_RADIUS)
RING_SIZE = drop_ring_gfx.RING_SIZE

WM_DESTROY = 0x0002
WM_TIMER = 0x0113
WM_USER = 0x0400
WM_SHOW_TOAST = WM_USER + 41
WM_APP_QUIT = WM_USER + 42

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

HWND_TOPMOST = ctypes.c_void_p(-1)
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_HIDEWINDOW = 0x0080
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001

CF_HDROP = 15
DVASPECT_CONTENT = 1
TYMED_HGLOBAL = 1
DROPEFFECT_NONE = 0
DROPEFFECT_COPY = 1
S_OK = 0
E_NOINTERFACE = -2147467262


def hit_test_slice(dx: float, dy: float) -> str:
    """Map cursor offset (dx, dy) from ring center to a slice id or 'cancel'."""
    dist = math.hypot(dx, dy)
    if dist < INNER_RADIUS or dist > OUTER_RADIUS + 24:
        return "cancel"
    if abs(dy) >= abs(dx):
        return "send" if dy < 0 else "shelf"
    return "zip" if dx > 0 else "qr"


class GestureDetector:
    """Pure state machine for Zero-Drag Double-Tap Ctrl, Mouse Shake, Right-Click Drag & Ctrl+Drag.

    Anti-lasso protection: plain left-button marquee selection in File Explorer never triggers the ring.
    """

    def __init__(
        self,
        threshold_px: int = 8,
        scope_filter: Callable[[int, int], bool] | None = None,
    ) -> None:
        self.threshold_px = threshold_px
        self.scope_filter = scope_filter or win_native.is_file_manager_at
        self.paused = False
        self._was_down = False
        self._in_scope = False
        self._start_x = 0
        self._start_y = 0
        self._last_x = 0
        self._last_dir = 0
        self._drag_moved = False
        self._flips: list[float] = []
        self._open = False
        self._cancelled = False
        self._was_ctrl = False
        self._ctrl_down_ts = 0.0
        self._last_ctrl_tap_ts = 0.0

    def reset(self) -> None:
        self._was_down = False
        self._in_scope = False
        self._last_dir = 0
        self._drag_moved = False
        self._flips.clear()
        self._open = False
        self._cancelled = False

    def update(
        self,
        x: int,
        y: int,
        lbutton_down: bool,
        ctrl_down: bool,
        esc_down: bool = False,
        rbutton_down: bool = False,
        now: float | None = None,
    ) -> tuple[str | None, int, int]:
        ts = time.monotonic() if now is None else now
        if self.paused:
            self._was_ctrl = False
            if self._open:
                self.reset()
                return ("close", x, y)
            self.reset()
            return (None, x, y)

        if esc_down and self._open:
            self._open = False
            self._cancelled = True
            return ("close", x, y)

        # Clean Double-Tap Ctrl while NOT dragging -> Zero-Drag selection ring
        if not lbutton_down and not self._open:
            if ctrl_down and not self._was_ctrl:
                self._was_ctrl = True
                self._ctrl_down_ts = ts
            elif not ctrl_down and self._was_ctrl:
                self._was_ctrl = False
                if (ts - self._ctrl_down_ts) <= 0.30 and self.scope_filter(x, y):
                    if self._last_ctrl_tap_ts and (ts - self._last_ctrl_tap_ts) <= 0.38:
                        self._last_ctrl_tap_ts = 0.0
                        return ("open_selection", x, y)
                    self._last_ctrl_tap_ts = ts
        else:
            self._was_ctrl = ctrl_down

        if lbutton_down and not self._was_down:
            self._was_down = True
            self._start_x = x
            self._start_y = y
            self._last_x = x
            self._last_dir = 0
            self._drag_moved = False
            self._flips.clear()
            self._cancelled = False
            self._in_scope = bool(self.scope_filter(x, y))
            return (None, x, y)

        if not lbutton_down:
            was_open = self._open
            self.reset()
            return ("close", x, y) if was_open else (None, x, y)

        if not self._open and self._in_scope and not self._cancelled:
            if not self._drag_moved:
                self._drag_moved = abs(x - self._start_x) > self.threshold_px or abs(y - self._start_y) > self.threshold_px
            if self._drag_moved:
                # 1) Horizontal mouse shake detection (3 direction flips within 0.45s)
                dx_step = x - self._last_x
                if abs(dx_step) >= 14:
                    cur_dir = 1 if dx_step > 0 else -1
                    if self._last_dir and cur_dir != self._last_dir:
                        self._flips.append(ts)
                        self._flips = [t for t in self._flips if (ts - t) <= 0.45]
                    self._last_dir = cur_dir
                    self._last_x = x
                shook = len(self._flips) >= 3
                if ctrl_down or rbutton_down or shook:
                    self._open = True
                    self._flips.clear()
                    return ("open", x, y)

        return (None, x, y)


_FORMATETC = win_native._FORMATETC
_STGMEDIUM = win_native._STGMEDIUM
_extract_cf_hdrop_from_data_object = win_native.extract_cf_hdrop_from_data_object


def _unpack_pointl(pt_raw: int) -> tuple[int, int]:
    x = ctypes.c_int32(pt_raw & 0xFFFFFFFF).value
    y = ctypes.c_int32((pt_raw >> 32) & 0xFFFFFFFF).value
    return x, y


class _IDropTargetVtbl(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", ctypes.c_void_p),
        ("AddRef", ctypes.c_void_p),
        ("Release", ctypes.c_void_p),
        ("DragEnter", ctypes.c_void_p),
        ("DragOver", ctypes.c_void_p),
        ("DragLeave", ctypes.c_void_p),
        ("Drop", ctypes.c_void_p),
    ]


class _IDropTargetObj(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(_IDropTargetVtbl))]


_IID_IUNKNOWN = bytes([0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46])
_IID_IDROPTARGET = bytes([0x22, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46])


class _OleDropTarget:
    """Minimal pure-ctypes COM IDropTarget implementation for ole32.RegisterDragDrop."""

    def __init__(
        self,
        on_enter: Callable[[list[Path], int, int], int],
        on_over: Callable[[int, int], int],
        on_leave: Callable[[], None],
        on_drop: Callable[[list[Path], int, int], int],
    ) -> None:
        self._refcount = 1
        self._on_enter = on_enter
        self._on_over = on_over
        self._on_leave = on_leave
        self._on_drop = on_drop

        QI = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        ADDREF = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
        ENTER = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_uint64, ctypes.POINTER(wintypes.DWORD)
        )
        OVER = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, wintypes.DWORD, ctypes.c_uint64, ctypes.POINTER(wintypes.DWORD)
        )
        LEAVE = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)

        def _qi(this, riid, ppv):
            raw = ctypes.string_at(riid, 16)
            if raw in (_IID_IUNKNOWN, _IID_IDROPTARGET):
                ppv[0] = this
                self._refcount += 1
                return S_OK
            ppv[0] = 0
            return E_NOINTERFACE

        def _addref(this):
            self._refcount += 1
            return self._refcount

        def _release(this):
            self._refcount = max(0, self._refcount - 1)
            return self._refcount

        def _enter(this, p_data_obj, key_state, pt_raw, pdw_effect):
            x, y = _unpack_pointl(pt_raw)
            paths = _extract_cf_hdrop_from_data_object(p_data_obj)
            pdw_effect[0] = self._on_enter(paths, x, y)
            return S_OK

        def _over(this, key_state, pt_raw, pdw_effect):
            x, y = _unpack_pointl(pt_raw)
            pdw_effect[0] = self._on_over(x, y)
            return S_OK

        def _leave(this):
            self._on_leave()
            return S_OK

        def _drop(this, p_data_obj, key_state, pt_raw, pdw_effect):
            x, y = _unpack_pointl(pt_raw)
            paths = _extract_cf_hdrop_from_data_object(p_data_obj)
            pdw_effect[0] = self._on_drop(paths, x, y)
            return S_OK

        self._cbs = (QI(_qi), ADDREF(_addref), ADDREF(_release), ENTER(_enter), OVER(_over), LEAVE(_leave), ENTER(_drop))
        self._vtbl = _IDropTargetVtbl(*(ctypes.cast(cb, ctypes.c_void_p).value for cb in self._cbs))
        self._obj = _IDropTargetObj(ctypes.pointer(self._vtbl))
        self.com_ptr = ctypes.addressof(self._obj)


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


class DropRingApp:
    """Pure Win32 main-thread host: 60 FPS GDI+ layered Drop Ring + OLE IDropTarget."""

    def __init__(
        self,
        on_drop_action: Callable[[str, list[Path]], str],
        is_enabled: Callable[[], bool],
    ) -> None:
        self._on_drop_action = on_drop_action
        self._is_enabled = is_enabled
        self._detector = GestureDetector()
        self._anim = drop_ring_gfx.RingAnimState()
        self._renderer: drop_ring_gfx.GdiPlusRingRenderer | None = None
        self._hwnd = 0
        self._drop_target: _OleDropTarget | None = None
        self._wndproc_ref = None
        self._left = 0
        self._top = 0
        self._cx = 0
        self._cy = 0
        self._window_shown = False
        self._last_tick = time.monotonic()
        self._toast_text = ""
        self._selection_mode = False
        self._selection_paths: list[Path] = []
        self._sel_prev_lbtn = False

    def run(self) -> None:
        if sys.platform != "win32":
            return
        win_native.enable_dpi_awareness()
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        ole32.OleInitialize.argtypes = [ctypes.c_void_p]
        ole32.OleInitialize.restype = ctypes.c_long
        ole32.RegisterDragDrop.argtypes = [wintypes.HWND, ctypes.c_void_p]
        ole32.RegisterDragDrop.restype = ctypes.c_long
        ole32.RevokeDragDrop.argtypes = [wintypes.HWND]
        ole32.OleUninitialize.argtypes = []
        ole32.OleInitialize(None)

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
        ]
        user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        self._user32 = user32

        self._renderer = drop_ring_gfx.GdiPlusRingRenderer(RING_SIZE)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = "WirelessUPDropRingLayered"

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_TIMER:
                self._tick()
                return 0
            if msg == WM_SHOW_TOAST:
                pt = win_native.get_cursor_pos() or (self._cx or 600, self._cy or 400)
                self._place_at(pt[0], pt[1])
                self._anim.start_done(self._toast_text)
                self._show_layered()
                self._render()
                return 0
            if msg == WM_APP_QUIT:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.KillTimer(hwnd, 1)
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wndproc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p).value
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        ex = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        self._hwnd = user32.CreateWindowExW(ex, cls_name, "WirelessUPRing", WS_POPUP, 0, 0, RING_SIZE, RING_SIZE, 0, 0, hinst, None)
        if not self._hwnd:
            return

        self._drop_target = _OleDropTarget(
            on_enter=self._on_ole_enter,
            on_over=self._on_ole_over,
            on_leave=self._on_ole_leave,
            on_drop=self._on_ole_drop,
        )
        ole32.RegisterDragDrop(self._hwnd, self._drop_target.com_ptr)
        user32.SetTimer(self._hwnd, 1, 16, None)

        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            ole32.RevokeDragDrop(self._hwnd)
            if self._renderer:
                self._renderer.close()
            ole32.OleUninitialize()

    def request_quit(self) -> None:
        if sys.platform == "win32" and self._hwnd:
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            u32.PostMessageW(self._hwnd, WM_APP_QUIT, 0, 0)

    def show_toast(self, message: str) -> None:
        if sys.platform == "win32" and self._hwnd:
            self._toast_text = message
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            u32.PostMessageW(self._hwnd, WM_SHOW_TOAST, 0, 0)

    def _place_at(self, cx: int, cy: int) -> None:
        area = win_native.get_monitor_work_area(cx, cy)
        self._left, self._top = win_native.clamp_square_to_area(cx, cy, RING_SIZE, area)
        self._cx = self._left + RING_SIZE // 2
        self._cy = self._top + RING_SIZE // 2

    def _show_layered(self) -> None:
        self._window_shown = True
        self._user32.SetWindowPos(
            self._hwnd, HWND_TOPMOST, self._left, self._top, RING_SIZE, RING_SIZE,
            SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )

    def _hide_layered(self) -> None:
        if not self._window_shown:
            return
        self._window_shown = False
        self._anim.reset()
        self._user32.SetWindowPos(
            self._hwnd, HWND_TOPMOST, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_HIDEWINDOW,
        )

    def _render(self) -> None:
        if self._renderer and self._hwnd:
            self._renderer.render_to_layered_hwnd(self._hwnd, self._left, self._top, self._anim)

    def _on_ole_enter(self, paths: list[Path], x: int, y: int) -> int:
        if not paths:
            self._hide_layered()
            return DROPEFFECT_NONE
        if not self._anim.visible:
            self._place_at(x, y)
            self._anim.start_open(file_count=len(paths))
            self._show_layered()
        self._anim.active_slice = hit_test_slice(x - self._cx, y - self._cy)
        self._render()
        return DROPEFFECT_COPY if self._anim.active_slice != "cancel" else DROPEFFECT_NONE

    def _on_ole_over(self, x: int, y: int) -> int:
        if not self._anim.visible:
            return DROPEFFECT_NONE
        self._anim.active_slice = hit_test_slice(x - self._cx, y - self._cy)
        return DROPEFFECT_COPY if self._anim.active_slice != "cancel" else DROPEFFECT_NONE

    def _on_ole_leave(self) -> None:
        if self._anim.visible and not self._anim.is_done:
            self._anim.active_slice = "cancel"

    def _on_ole_drop(self, paths: list[Path], x: int, y: int) -> int:
        chosen = hit_test_slice(x - self._cx, y - self._cy)
        self._detector.reset()
        if not paths or chosen == "cancel":
            self._hide_layered()
            return DROPEFFECT_NONE

        self._anim.start_done("Mengirim...")
        self._render()

        def _work():
            msg = self._on_drop_action(chosen, paths)
            if msg:
                self._anim.done_text = msg

        threading.Thread(target=_work, daemon=True).start()
        return DROPEFFECT_COPY

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.05, max(0.001, now - self._last_tick))
        self._last_tick = now

        if self._anim.is_done:
            self._anim.step(dt)
            if self._anim.done_finished:
                self._hide_layered()
            else:
                self._render()
            return

        self._detector.paused = not self._is_enabled()
        pt = win_native.get_cursor_pos()
        if pt is None:
            if self._window_shown:
                self._hide_layered()
            self._detector.reset()
            return

        x, y = pt
        lbtn = win_native.is_key_down(win_native.VK_LBUTTON)
        rbtn = win_native.is_key_down(win_native.VK_RBUTTON)
        ctrl = win_native.is_key_down(win_native.VK_CONTROL)
        esc = win_native.is_key_down(win_native.VK_ESCAPE)

        # Zero-Drag Selection Mode: hover slice & left-click (or Esc to cancel)
        if self._selection_mode:
            if esc:
                self._selection_mode = False
                self._selection_paths = []
                self._hide_layered()
                return
            self._anim.active_slice = hit_test_slice(x - self._cx, y - self._cy)
            if lbtn and not self._sel_prev_lbtn:
                chosen = self._anim.active_slice
                paths = list(self._selection_paths)
                self._selection_mode = False
                self._selection_paths = []
                self._sel_prev_lbtn = True
                self._detector.reset()
                if not paths or chosen == "cancel":
                    self._hide_layered()
                    return
                self._anim.start_done("Sending...")
                self._render()

                def _sel_work():
                    msg = self._on_drop_action(chosen, paths)
                    if msg:
                        self._anim.done_text = msg

                threading.Thread(target=_sel_work, daemon=True).start()
                return
            self._sel_prev_lbtn = lbtn
            self._anim.step(dt)
            self._render()
            return

        ev, ox, oy = self._detector.update(
            x, y,
            lbutton_down=lbtn,
            ctrl_down=ctrl,
            esc_down=esc,
            rbutton_down=rbtn,
            now=now,
        )
        if ev == "open_selection":
            paths = win_native.get_active_explorer_selection()
            if paths:
                self._selection_paths = paths
                self._selection_mode = True
                self._sel_prev_lbtn = lbtn
                self._place_at(ox, oy)
                self._anim.start_open(file_count=len(paths))
                self._show_layered()
                self._render()
        elif ev == "open":
            self._place_at(ox, oy)
            self._anim.start_armed_invisible()
            self._show_layered()
            self._render()
        elif ev == "close":
            if not self._anim.is_done:
                self._hide_layered()
        elif self._anim.visible:
            if self._anim.step(dt):
                self._render()
