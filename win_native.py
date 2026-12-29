"""Zero-dependency Windows Win32 helpers (cursor, window scope, clipboard text/PNG, autostart)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import zlib
from pathlib import Path

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_CONTROL = 0x11
VK_ESCAPE = 0x1B

CF_HDROP = 15
CF_DIB = 8
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
GA_ROOT = 2
GA_ROOTOWNER = 3
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_FILE_MANAGER_CLASSES = frozenset({"CabinetWClass", "ExploreWClass", "Progman", "WorkerW"})
_FILE_MANAGER_PROCS = frozenset({
    "explorer", "files", "dopus", "totalcmd64", "totalcmd",
    "xyplorer", "onecommander", "q-dir", "freecommander", "fpilot",
})

_RUN_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_AUTOSTART_NAME = "WirelessUP"

_IS_WIN = sys.platform == "win32"
if _IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalSize.restype = ctypes.c_size_t
    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterClipboardFormatW.restype = wintypes.UINT
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    _user32.FindWindowExW.restype = wintypes.HWND


def is_file_manager_window(class_name: str, process_name: str = "") -> bool:
    if class_name in _FILE_MANAGER_CLASSES:
        return True
    return process_name.lower().removesuffix(".exe") in _FILE_MANAGER_PROCS


def get_cursor_pos() -> tuple[int, int] | None:
    if not _IS_WIN:
        return None
    pt = wintypes.POINT()
    if not _user32.GetCursorPos(ctypes.byref(pt)):
        return None
    return (pt.x, pt.y)


def is_key_down(vk: int) -> bool:
    if not _IS_WIN:
        return False
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


def _class_name_of(hwnd: int) -> str:
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    n = _user32.GetClassNameW(hwnd, buf, 256)
    return buf.value[:n] if n > 0 else ""


def _process_name_of(hwnd: int) -> str:
    if not hwnd:
        return ""
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    hproc = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if _kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return Path(buf.value[: size.value]).stem
        return ""
    finally:
        _kernel32.CloseHandle(hproc)


def is_file_manager_at(x: int, y: int) -> bool:
    if not _IS_WIN:
        return False
    hwnd = _user32.WindowFromPoint(wintypes.POINT(x, y))
    if not hwnd:
        return False
    root = _user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    owner = _user32.GetAncestor(root, GA_ROOTOWNER)
    if owner and owner != root and _class_name_of(owner) in ("Progman", "WorkerW"):
        root = owner
    return is_file_manager_window(_class_name_of(root), _process_name_of(root))


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def dib_to_png(dib: bytes) -> bytes:
    """Convert Windows CF_DIB (24/32-bit BI_RGB or BI_BITFIELDS) bytes into a PNG image."""
    if len(dib) < 40:
        raise ValueError("DIB buffer too short")
    hdr_size, w, h, _, bpp, comp, _, _, _, clr_used, _ = struct.unpack_from("<IiiHHIIiiII", dib, 0)
    if w <= 0 or h == 0 or bpp not in (24, 32) or comp not in (0, 3):
        raise ValueError(f"Unsupported DIB format: w={w} h={h} bpp={bpp} comp={comp}")

    top_down = h < 0
    abs_h = abs(h)
    mask_extra = 12 if (comp == 3 and hdr_size == 40) else 0
    offset = hdr_size + mask_extra + (clr_used * 4 if bpp <= 8 else 0)
    bpp_bytes = bpp // 8
    stride = ((w * bpp + 31) // 32) * 4
    if offset + stride * abs_h > len(dib):
        raise ValueError("Truncated DIB pixel buffer")

    row_len = w * bpp_bytes
    rows: list[bytes] = []
    y_iter = range(abs_h) if top_down else range(abs_h - 1, -1, -1)
    for y in y_iter:
        start = offset + y * stride
        raw_row = dib[start : start + row_len]
        out = bytearray(1 + w * 3)
        out[0] = 0
        out[1::3] = raw_row[2::bpp_bytes]
        out[2::3] = raw_row[1::bpp_bytes]
        out[3::3] = raw_row[0::bpp_bytes]
        rows.append(bytes(out))

    ihdr = struct.pack(">IIBBBBB", w, abs_h, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"".join(rows), 6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _open_clipboard_retry(retries: int = 8, delay: float = 0.03) -> bool:
    """Retry OpenClipboard briefly to survive short locks held by source apps or ClipboardSvc."""
    if not _IS_WIN:
        return False
    for i in range(retries):
        if _user32.OpenClipboard(None):
            return True
        if i + 1 < retries:
            time.sleep(delay)
    return False


def clipboard_get_text() -> str:
    if not _open_clipboard_retry():
        return ""
    try:
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def clipboard_set_text(text: str) -> bool:
    if not _open_clipboard_retry():
        return False
    try:
        _user32.EmptyClipboard()
        encoded = (text + "\x00").encode("utf-16-le")
        hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            _kernel32.GlobalUnlock(hmem)
        return bool(_user32.SetClipboardData(CF_UNICODETEXT, hmem))
    finally:
        _user32.CloseClipboard()


def clipboard_get_png() -> bytes | None:
    if not _open_clipboard_retry():
        return None
    raw_png = None
    dib = None
    try:
        png_fmt = _user32.RegisterClipboardFormatW("PNG")
        if png_fmt:
            h_png = _user32.GetClipboardData(png_fmt)
            if h_png:
                sz = _kernel32.GlobalSize(h_png)
                ptr = _kernel32.GlobalLock(h_png)
                if ptr and sz >= 8:
                    try:
                        cand = ctypes.string_at(ptr, sz)
                        if cand.startswith(b"\x89PNG\r\n\x1a\n"):
                            raw_png = cand
                    finally:
                        _kernel32.GlobalUnlock(h_png)
        if raw_png is None:
            handle = _user32.GetClipboardData(CF_DIB)
            if handle:
                size = _kernel32.GlobalSize(handle)
                ptr = _kernel32.GlobalLock(handle)
                if ptr and size >= 40:
                    try:
                        dib = ctypes.string_at(ptr, size)
                    finally:
                        _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()
    if raw_png is not None:
        return raw_png
    if dib is None:
        return None
    try:
        return dib_to_png(dib)
    except ValueError:
        return None


def get_clipboard_seq() -> int:
    if not _IS_WIN:
        return 0
    try:
        _user32.GetClipboardSequenceNumber.argtypes = []
        _user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
        return int(_user32.GetClipboardSequenceNumber())
    except Exception:
        return 0


class _GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", ctypes.c_uint32),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", ctypes.c_int),
        ("SuppressExternalCodecs", ctypes.c_int),
    ]


def clipboard_set_image_file(image_path: Path) -> bool:
    """Load PNG/JPEG/WEBP/BMP via GDI+ and place CF_BITMAP into Windows Clipboard."""
    if not _IS_WIN or not image_path.is_file():
        return False
    CF_BITMAP = 2
    gdip = ctypes.WinDLL("gdiplus")
    gdi32 = ctypes.WinDLL("gdi32")
    gdip.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(_GdiplusStartupInput), ctypes.c_void_p]
    gdip.GdiplusStartup.restype = ctypes.c_int
    gdip.GdiplusShutdown.argtypes = [ctypes.c_size_t]
    gdip.GdipCreateBitmapFromFile.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    gdip.GdipCreateBitmapFromFile.restype = ctypes.c_int
    gdip.GdipCreateHBITMAPFromBitmap.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32]
    gdip.GdipCreateHBITMAPFromBitmap.restype = ctypes.c_int
    gdip.GdipDisposeImage.argtypes = [ctypes.c_void_p]
    gdi32.DeleteObject.argtypes = [ctypes.c_void_p]

    tok = ctypes.c_size_t(0)
    si = _GdiplusStartupInput(1, None, 0, 0)
    if gdip.GdiplusStartup(ctypes.byref(tok), ctypes.byref(si), None) != 0:
        return False
    bmp = ctypes.c_void_p()
    hbm = ctypes.c_void_p()
    transferred = False
    try:
        if gdip.GdipCreateBitmapFromFile(str(image_path.resolve()), ctypes.byref(bmp)) != 0 or not bmp.value:
            return False
        if gdip.GdipCreateHBITMAPFromBitmap(bmp, ctypes.byref(hbm), 0xFF000000) != 0 or not hbm.value:
            return False
        if not _open_clipboard_retry():
            return False
        try:
            _user32.EmptyClipboard()
            transferred = bool(_user32.SetClipboardData(CF_BITMAP, hbm))
            return transferred
        finally:
            _user32.CloseClipboard()
    finally:
        if hbm.value and not transferred:
            gdi32.DeleteObject(hbm)
        if bmp.value:
            gdip.GdipDisposeImage(bmp)
        gdip.GdiplusShutdown(tok)


def get_autostart() -> bool:
    if not _IS_WIN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, _AUTOSTART_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool, command: str = "") -> bool:
    if not _IS_WIN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled and command:
                winreg.SetValueEx(key, _AUTOSTART_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, _AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def open_in_explorer(path: Path) -> None:
    if _IS_WIN and path.exists():
        os.startfile(str(path))


_KNOWN_WIN_APPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("winrar", "WinRAR", ("WinRAR\\WinRAR.exe",)),
    ("7zip", "7-Zip File Manager", ("7-Zip\\7zFM.exe",)),
    ("totalcmd", "Total Commander", ("totalcmd\\TOTALCMD64.EXE", "totalcmd\\TOTALCMD.EXE")),
    ("files", "Files App", ("Files\\Files.exe",)),
    ("onecommander", "OneCommander", ("OneCommander\\OneCommander.exe",)),
)


def detect_windows_apps(search_roots: list[Path] | None = None) -> list[dict]:
    """Discover common installed Windows file managers / archivers for quick selection."""
    if search_roots is None:
        roots: list[Path] = []
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            val = os.environ.get(env_key, "")
            if val:
                p = Path(val)
                if p.is_dir():
                    roots.append(p)
        c_root = Path("C:\\")
        if c_root.is_dir():
            roots.append(c_root)
    else:
        roots = [Path(r) for r in search_roots]

    found: list[dict] = []
    seen_ids: set[str] = set()
    for app_id, label, rels in _KNOWN_WIN_APPS:
        for base in roots:
            if app_id in seen_ids:
                break
            for rel in rels:
                cand = base / rel
                if cand.is_file():
                    found.append({"id": app_id, "name": label, "path": str(cand.resolve())})
                    seen_ids.add(app_id)
                    break
    return found


def _shell_reveal_file(resolved: Path) -> bool:
    """Reuse an open Explorer window (or launch a new one), focus it, and highlight the file."""
    if not _IS_WIN:
        return False
    ole32 = ctypes.WinDLL("ole32")
    shell32 = ctypes.WinDLL("shell32")
    ole32.CoInitialize.argtypes = [ctypes.c_void_p]
    ole32.CoInitialize.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
    shell32.ILCreateFromPathW.restype = ctypes.c_void_p
    shell32.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.DWORD]
    shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
    shell32.ILFree.argtypes = [ctypes.c_void_p]

    hr_init = ole32.CoInitialize(None)
    pidl = shell32.ILCreateFromPathW(str(resolved))
    if not pidl:
        if hr_init >= 0:
            ole32.CoUninitialize()
        return False
    try:
        hr = shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0)
        return hr == 0
    finally:
        shell32.ILFree(pidl)
        if hr_init >= 0:
            ole32.CoUninitialize()


def open_received_file(path: Path, mode: str = "explorer", custom_exe: str = "") -> bool:
    """Launch Explorer (reusing running window or starting new), default app, or custom EXE."""
    if not _IS_WIN:
        return False
    resolved = Path(path).resolve()
    if not resolved.exists():
        return False

    norm_mode = (mode or "explorer").lower()
    if norm_mode == "custom" and custom_exe:
        exe_p = Path(custom_exe)
        if exe_p.is_file():
            try:
                subprocess.Popen([str(exe_p.resolve()), str(resolved)])
                return True
            except OSError:
                pass
    if norm_mode == "default_app":
        try:
            os.startfile(str(resolved))
            return True
        except OSError:
            pass

    if resolved.is_file():
        if _shell_reveal_file(resolved):
            return True
        try:
            subprocess.Popen(["explorer.exe", f"/select,{resolved}"])
            return True
        except OSError:
            return False
    try:
        os.startfile(str(resolved))
        return True
    except OSError:
        return False


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def enable_dpi_awareness() -> None:
    """Switch process to Per-Monitor DPI Aware V2 so cursor and window pixels match 1:1."""
    if not _IS_WIN:
        return
    try:
        fn = _user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        if fn(ctypes.c_void_p(-4)):  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            return
    except Exception:
        pass
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass


def get_monitor_work_area(x: int, y: int) -> tuple[int, int, int, int]:
    """Return (left, top, right, bottom) physical work area of monitor containing (x, y)."""
    if not _IS_WIN:
        return (0, 0, 1920, 1080)
    try:
        _user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        _user32.MonitorFromPoint.restype = wintypes.HMONITOR
        _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        _user32.GetMonitorInfoW.restype = wintypes.BOOL
        hmon = _user32.MonitorFromPoint(wintypes.POINT(x, y), 2)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if hmon and _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            return (r.left, r.top, r.right, r.bottom)
    except Exception:
        pass
    return (0, 0, 1920, 1080)


def clamp_square_to_area(cx: int, cy: int, size: int, area: tuple[int, int, int, int]) -> tuple[int, int]:
    """Center a size x size window on (cx, cy) while keeping it strictly inside area."""
    left_b, top_b, right_b, bottom_b = area
    left = max(left_b, min(cx - size // 2, right_b - size))
    top = max(top_b, min(cy - size // 2, bottom_b - size))
    return (left, top)


class _COM_GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text: str) -> "_COM_GUID":
        g = cls()
        ctypes.WinDLL("ole32").CLSIDFromString(wintypes.LPCWSTR(text), ctypes.byref(g))
        return g


class _COM_VARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.WORD),
        ("r1", wintypes.WORD),
        ("r2", wintypes.WORD),
        ("r3", wintypes.WORD),
        ("lVal", ctypes.c_int64),
        ("pad", ctypes.c_int64),
    ]


class _FORMATETC(ctypes.Structure):
    _fields_ = [
        ("cfFormat", wintypes.WORD),
        ("ptd", ctypes.c_void_p),
        ("dwAspect", wintypes.DWORD),
        ("lindex", wintypes.LONG),
        ("tymed", wintypes.DWORD),
    ]


class _STGMEDIUM(ctypes.Structure):
    _fields_ = [
        ("tymed", wintypes.DWORD),
        ("hGlobal", ctypes.c_void_p),
        ("pUnkForRelease", ctypes.c_void_p),
    ]


def _com_vfn(ptr: int | ctypes.c_void_p, slot: int, restype, *argtypes):
    vtbl_ptr = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    vtbl = ctypes.cast(vtbl_ptr, ctypes.POINTER(ctypes.c_void_p))
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[slot])


def extract_cf_hdrop_from_data_object(p_data_obj: int) -> list[Path]:
    """Read file paths from an OLE/Shell IDataObject (slot 3 = GetData) and release STGMEDIUM."""
    if not p_data_obj or not _IS_WIN:
        return []
    get_data_fn = _com_vfn(
        p_data_obj, 3, ctypes.c_long, ctypes.POINTER(_FORMATETC), ctypes.POINTER(_STGMEDIUM)
    )
    fmt = _FORMATETC(CF_HDROP, None, 1, -1, 1)
    med = _STGMEDIUM()
    if get_data_fn(p_data_obj, ctypes.byref(fmt), ctypes.byref(med)) != 0 or not med.hGlobal:
        return []

    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    ole32.ReleaseStgMedium.argtypes = [ctypes.POINTER(_STGMEDIUM)]
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT

    paths: list[Path] = []
    try:
        count = shell32.DragQueryFileW(med.hGlobal, 0xFFFFFFFF, None, 0)
        for i in range(count):
            n = shell32.DragQueryFileW(med.hGlobal, i, None, 0)
            buf = ctypes.create_unicode_buffer(n + 1)
            shell32.DragQueryFileW(med.hGlobal, i, buf, n + 1)
            if buf.value:
                paths.append(Path(buf.value))
    finally:
        ole32.ReleaseStgMedium(ctypes.byref(med))
    return paths


def get_active_explorer_selection() -> list[Path]:
    """Query selected files/folders in active Win10/Win11 Explorer tab or Desktop without touching clipboard."""
    if not _IS_WIN:
        return []
    fg = _user32.GetForegroundWindow()
    if not fg:
        return []
    cls = _class_name_of(fg)
    if cls not in _FILE_MANAGER_CLASSES:
        return []

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitialize.argtypes = [ctypes.c_void_p]
    ole32.CoInitialize.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_COM_GUID), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(_COM_GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long

    hr_init = ole32.CoInitialize(None)
    sw = ctypes.c_void_p()
    try:
        clsid_sw = _COM_GUID.from_str("{9BA05972-F6A8-11CF-A442-00A0C90A8F39}")
        iid_sw = _COM_GUID.from_str("{85CB6900-4D95-11CF-960C-0080C7F4EE85}")
        iid_sp = _COM_GUID.from_str("{6D5140C1-7436-11CE-8034-00AA006009FA}")
        sid_tlb = _COM_GUID.from_str("{4C96BE40-915C-11CF-99D3-00AA004AE837}")
        iid_sb = _COM_GUID.from_str("{000214E2-0000-0000-C000-000000000046}")
        iid_do = _COM_GUID.from_str("{0000010E-0000-0000-C000-000000000046}")

        if ole32.CoCreateInstance(ctypes.byref(clsid_sw), None, 4, ctypes.byref(iid_sw), ctypes.byref(sw)) != 0 or not sw.value:
            return []

        def _selection_from_disp(disp_ptr: ctypes.c_void_p, want_tab: int, want_root: int) -> list[Path] | None:
            sp = ctypes.c_void_p()
            sb = ctypes.c_void_p()
            sv = ctypes.c_void_p()
            do = ctypes.c_void_p()
            try:
                if _com_vfn(disp_ptr, 0, ctypes.c_long, ctypes.POINTER(_COM_GUID), ctypes.POINTER(ctypes.c_void_p))(
                    disp_ptr, ctypes.byref(iid_sp), ctypes.byref(sp)
                ) != 0 or not sp.value:
                    return None
                if _com_vfn(sp, 3, ctypes.c_long, ctypes.POINTER(_COM_GUID), ctypes.POINTER(_COM_GUID), ctypes.POINTER(ctypes.c_void_p))(
                    sp, ctypes.byref(sid_tlb), ctypes.byref(iid_sb), ctypes.byref(sb)
                ) != 0 or not sb.value:
                    return None
                if want_root:
                    tab_hwnd = wintypes.HWND()
                    _com_vfn(sb, 3, ctypes.c_long, ctypes.POINTER(wintypes.HWND))(sb, ctypes.byref(tab_hwnd))
                    if not tab_hwnd.value:
                        return None
                    root_hwnd = _user32.GetAncestor(tab_hwnd.value, GA_ROOT) or tab_hwnd.value
                    if want_tab and tab_hwnd.value != want_tab:
                        return None
                    if not want_tab and root_hwnd != want_root:
                        return None
                if _com_vfn(sb, 15, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(sb, ctypes.byref(sv)) != 0 or not sv.value:
                    return []
                if _com_vfn(sv, 15, ctypes.c_long, wintypes.UINT, ctypes.POINTER(_COM_GUID), ctypes.POINTER(ctypes.c_void_p))(
                    sv, 1, ctypes.byref(iid_do), ctypes.byref(do)
                ) != 0 or not do.value:
                    return []
                return extract_cf_hdrop_from_data_object(do.value)
            finally:
                for obj in (do, sv, sb, sp):
                    if obj.value:
                        _com_vfn(obj, 2, ctypes.c_ulong)(obj)

        if cls in ("Progman", "WorkerW"):
            empty = _COM_VARIANT(0, 0, 0, 0, 0, 0)
            hwnd_out = ctypes.c_long(0)
            disp = ctypes.c_void_p()
            hr = _com_vfn(
                sw, 12, ctypes.c_long,
                ctypes.POINTER(_COM_VARIANT), ctypes.POINTER(_COM_VARIANT),
                ctypes.c_int, ctypes.POINTER(ctypes.c_long), ctypes.c_int,
                ctypes.POINTER(ctypes.c_void_p),
            )(sw, ctypes.byref(empty), ctypes.byref(empty), 8, ctypes.byref(hwnd_out), 1, ctypes.byref(disp))
            if hr == 0 and disp.value:
                try:
                    return _selection_from_disp(disp, 0, 0) or []
                finally:
                    _com_vfn(disp, 2, ctypes.c_ulong)(disp)
            return []

        active_tab = _user32.FindWindowExW(fg, 0, "ShellTabWindowClass", None)
        cnt = ctypes.c_long(0)
        _com_vfn(sw, 7, ctypes.c_long, ctypes.POINTER(ctypes.c_long))(sw, ctypes.byref(cnt))
        for i in range(cnt.value):
            disp = ctypes.c_void_p()
            var = _COM_VARIANT(3, 0, 0, 0, i, 0)
            if _com_vfn(sw, 8, ctypes.c_long, _COM_VARIANT, ctypes.POINTER(ctypes.c_void_p))(sw, var, ctypes.byref(disp)) != 0 or not disp.value:
                continue
            try:
                res = _selection_from_disp(disp, active_tab, fg)
                if res is not None:
                    return res
            finally:
                _com_vfn(disp, 2, ctypes.c_ulong)(disp)
        return []
    except Exception:
        return []
    finally:
        if sw.value:
            _com_vfn(sw, 2, ctypes.c_ulong)(sw)
        if hr_init >= 0:
            ole32.CoUninitialize()


_REMOTE_VK_MAP = {
    "play_pause": 0xB3,  # VK_MEDIA_PLAY_PAUSE
    "next": 0xB0,        # VK_MEDIA_NEXT_TRACK
    "prev": 0xB1,        # VK_MEDIA_PREV_TRACK
    "vol_up": 0xAF,      # VK_VOLUME_UP
    "vol_down": 0xAE,    # VK_VOLUME_DOWN
    "vol_mute": 0xAD,    # VK_VOLUME_MUTE
}


def open_safe_url(url: str) -> bool:
    """Open ONLY http:// or https:// URLs in the default browser."""
    raw = str(url or "").strip()
    if not raw or " " in raw:
        return False
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return False
    try:
        return bool(webbrowser.open(raw))
    except Exception:
        return False


def execute_remote_action(action: str) -> bool:
    """Execute a safe Win32 remote control action (media, volume, lock, display off)."""
    act = str(action or "").strip().lower()
    if not act:
        return False
    if act in _REMOTE_VK_MAP:
        if not _IS_WIN:
            return True
        vk = _REMOTE_VK_MAP[act]
        _user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, wintypes.DWORD, ctypes.c_size_t]
        _user32.keybd_event(vk, 0, 0, 0)
        _user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
        return True
    if act == "lock":
        if not _IS_WIN:
            return True
        _user32.LockWorkStation.argtypes = []
        _user32.LockWorkStation.restype = wintypes.BOOL
        return bool(_user32.LockWorkStation())
    if act == "screen_off":
        if not _IS_WIN:
            return True
        _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        _user32.PostMessageW.restype = wintypes.BOOL
        return bool(_user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2))
    return False


FAT32_MAX_BYTES = (4 * 1024 * 1024 * 1024) - 1
_FSCTL_SET_SPARSE = 0x000900C4
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001

if _IS_WIN:
    _kernel32.DeviceIoControl.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    _kernel32.DeviceIoControl.restype = wintypes.BOOL
    _kernel32.GetVolumeInformationW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    _kernel32.GetVolumeInformationW.restype = wintypes.BOOL
    _kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    _kernel32.SetThreadExecutionState.restype = wintypes.DWORD


def get_volume_filesystem(path: Path) -> str:
    """Return uppercase volume filesystem name (e.g. 'NTFS', 'FAT32', 'EXFAT') or '' on error."""
    if not _IS_WIN:
        return ""
    try:
        anchor = Path(path).resolve().anchor
        if not anchor:
            return ""
        fs_buf = ctypes.create_unicode_buffer(64)
        ok = _kernel32.GetVolumeInformationW(
            anchor, None, 0, None, None, None, fs_buf, len(fs_buf)
        )
        return fs_buf.value.strip().upper() if ok else ""
    except Exception:
        return ""


def set_ntfs_sparse(fh, enable: bool = True) -> bool:
    """Toggle NTFS sparse attribute with 64-bit-safe DeviceIoControl HANDLE typing."""
    if not _IS_WIN:
        return False
    try:
        import msvcrt

        handle = wintypes.HANDLE(msvcrt.get_osfhandle(fh.fileno()))
        flag = ctypes.c_ubyte(1 if enable else 0)
        returned = wintypes.DWORD(0)
        return bool(
            _kernel32.DeviceIoControl(
                handle,
                _FSCTL_SET_SPARSE,
                ctypes.byref(flag),
                1,
                None,
                0,
                ctypes.byref(returned),
                None,
            )
        )
    except Exception:
        return False


class WakeLockController:
    """Ref-counted Windows ES_SYSTEM_REQUIRED keep-awake controller for large transfers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: set[str] = set()
        self._changed = threading.Event()
        self._stop = False
        self._thread: threading.Thread | None = None
        if _IS_WIN:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="wup-wakelock")
            self._thread.start()

    def acquire(self, token: str) -> None:
        with self._lock:
            was_active = bool(self._tokens)
            self._tokens.add(token)
            if not was_active:
                self._changed.set()

    def release(self, token: str) -> None:
        with self._lock:
            was_active = bool(self._tokens)
            self._tokens.discard(token)
            if was_active and not self._tokens:
                self._changed.set()

    def is_active(self) -> bool:
        with self._lock:
            return bool(self._tokens)

    def stop(self) -> None:
        with self._lock:
            self._stop = True
            self._tokens.clear()
            self._changed.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)

    def _loop(self) -> None:
        holding = False
        try:
            while True:
                self._changed.wait(timeout=30.0)
                self._changed.clear()
                with self._lock:
                    should_stop = self._stop
                    want_hold = bool(self._tokens) and not should_stop
                if want_hold:
                    try:
                        _kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
                        holding = True
                    except Exception:
                        pass
                elif holding:
                    try:
                        _kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
                    except Exception:
                        pass
                    holding = False
                if should_stop:
                    break
        finally:
            if holding:
                try:
                    _kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
                except Exception:
                    pass
