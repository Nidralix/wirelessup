"""Zero-dependency Windows Win32 helpers (cursor, window scope, clipboard text/PNG, autostart)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

VK_LBUTTON = 0x01
VK_CONTROL = 0x11
VK_ESCAPE = 0x1B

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
