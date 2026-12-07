"""60 FPS antialiased GDI+ & UpdateLayeredWindow renderer for the radial Drop Ring."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import sys

RING_SIZE = 280
INNER_RADIUS = 44.0
OUTER_RADIUS = 114.0
SLICE_GAP_DEG = 5.0
HOVER_EXPAND_PX = 9.0

SLICES = ("send", "zip", "shelf", "qr")
SLICE_LABELS = {
    "send": "Send",
    "zip": "Zip+Send",
    "shelf": "Shelf",
    "qr": "Dashboard",
}
# GDI+ angles: 0=right, 90=bottom, 180=left, 270=top (clockwise)
SLICE_START_DEG = {
    "send": 225.0,
    "zip": 315.0,
    "shelf": 45.0,
    "qr": 135.0,
}


def ease_out_back(t: float) -> float:
    t = max(0.0, min(1.0, t))
    c1 = 1.70158
    c3 = c1 + 1.0
    u = t - 1.0
    return 1.0 + c3 * (u * u * u) + c1 * (u * u)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_argb(c1: tuple[int, int, int, int], c2: tuple[int, int, int, int], t: float) -> int:
    a = int(lerp(c1[0], c2[0], t)) & 0xFF
    r = int(lerp(c1[1], c2[1], t)) & 0xFF
    g = int(lerp(c1[2], c2[2], t)) & 0xFF
    b = int(lerp(c1[3], c2[3], t)) & 0xFF
    return (a << 24) | (r << 16) | (g << 8) | b


class RingAnimState:
    """Pure 60 FPS animation state for opening spring, per-slice hover physics, and drop confirmation."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.armed_invisible = False
        self.visible = False
        self.open_t = 0.0
        self.active_slice = "cancel"
        self.file_count = 0
        self.hover_t = {s: 0.0 for s in SLICES}
        self.is_done = False
        self.done_t = 0.0
        self.done_text = ""
        self.done_finished = False

    def start_armed_invisible(self) -> None:
        self.reset()
        self.armed_invisible = True

    def start_open(self, file_count: int = 1) -> None:
        self.armed_invisible = False
        self.visible = True
        self.open_t = 0.0
        self.file_count = file_count
        self.is_done = False
        self.done_t = 0.0
        self.done_finished = False
        self.hover_t = {s: 0.0 for s in SLICES}

    def start_done(self, text: str) -> None:
        self.is_done = True
        self.done_t = 0.0
        self.done_text = text
        self.done_finished = False

    def step(self, dt: float) -> bool:
        moving = False
        if self.is_done:
            self.done_t = min(1.0, self.done_t + dt / 0.65)
            if self.done_t >= 1.0:
                self.done_finished = True
            return not self.done_finished

        if not self.visible:
            return False

        if self.open_t < 1.0:
            self.open_t = min(1.0, self.open_t + dt / 0.16)
            moving = True

        rate = min(1.0, dt * 18.0)
        for s in SLICES:
            target = 1.0 if s == self.active_slice else 0.0
            cur = self.hover_t[s]
            nxt = cur + (target - cur) * rate
            if abs(target - nxt) < 0.005:
                nxt = target
            else:
                moving = True
            self.hover_t[s] = nxt
        return moving


class _GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", wintypes.UINT),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", wintypes.BOOL),
        ("SuppressExternalCodecs", wintypes.BOOL),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _RectF(ctypes.Structure):
    _fields_ = [("X", ctypes.c_float), ("Y", ctypes.c_float), ("Width", ctypes.c_float), ("Height", ctypes.c_float)]


class GdiPlusRingRenderer:
    """Renders silky antialiased premultiplied-alpha frames into a layered Win32 HWND."""

    def __init__(self, size: int = RING_SIZE) -> None:
        self.size = size
        self._token = ctypes.c_void_p()
        self._ready = False
        if sys.platform != "win32":
            return

        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        self._gp = ctypes.WinDLL("gdiplus", use_last_error=True)
        self._bind_apis()

        inp = _GdiplusStartupInput(1, None, False, False)
        if self._gp.GdiplusStartup(ctypes.byref(self._token), ctypes.byref(inp), None) != 0:
            return

        self._screen_dc = self._user32.GetDC(None)
        self._mem_dc = self._gdi32.CreateCompatibleDC(self._screen_dc)
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = size
        bmi.biHeight = -size
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        self._bits = ctypes.c_void_p()
        self._hbmp = self._gdi32.CreateDIBSection(
            self._screen_dc, ctypes.byref(bmi), 0, ctypes.byref(self._bits), None, 0
        )
        self._old_bmp = self._gdi32.SelectObject(self._mem_dc, self._hbmp)

        self._font_family = ctypes.c_void_p()
        self._gp.GdipCreateFontFamilyFromName("Segoe UI", None, ctypes.byref(self._font_family))
        self._font_slice = ctypes.c_void_p()
        self._font_hub = ctypes.c_void_p()
        self._gp.GdipCreateFont(self._font_family, ctypes.c_float(12.5), 1, 2, ctypes.byref(self._font_slice))
        self._gp.GdipCreateFont(self._font_family, ctypes.c_float(11.0), 0, 2, ctypes.byref(self._font_hub))
        self._sfmt = ctypes.c_void_p()
        self._gp.GdipCreateStringFormat(0, 0, ctypes.byref(self._sfmt))
        self._gp.GdipSetStringFormatAlign(self._sfmt, 1)
        self._gp.GdipSetStringFormatLineAlign(self._sfmt, 1)
        self._ready = True

    def _bind_apis(self) -> None:
        u, g, gp = self._user32, self._gdi32, self._gp
        c_vp, c_f, c_i, c_u = ctypes.c_void_p, ctypes.c_float, ctypes.c_int, wintypes.UINT
        u.GetDC.argtypes = [wintypes.HWND]
        u.GetDC.restype = wintypes.HDC
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            wintypes.COLORREF, ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
        ]
        u.UpdateLayeredWindow.restype = wintypes.BOOL
        g.CreateCompatibleDC.argtypes = [wintypes.HDC]
        g.CreateCompatibleDC.restype = wintypes.HDC
        g.DeleteDC.argtypes = [wintypes.HDC]
        g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        g.SelectObject.restype = wintypes.HGDIOBJ
        g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        g.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.c_void_p, c_u, ctypes.POINTER(c_vp), wintypes.HANDLE, wintypes.DWORD
        ]
        g.CreateDIBSection.restype = wintypes.HBITMAP

        gp.GdiplusStartup.argtypes = [ctypes.POINTER(c_vp), ctypes.POINTER(_GdiplusStartupInput), c_vp]
        gp.GdiplusStartup.restype = c_i
        gp.GdiplusShutdown.argtypes = [c_vp]
        gp.GdipCreateFromHDC.argtypes = [wintypes.HDC, ctypes.POINTER(c_vp)]
        gp.GdipDeleteGraphics.argtypes = [c_vp]
        gp.GdipSetSmoothingMode.argtypes = [c_vp, c_i]
        gp.GdipSetTextRenderingHint.argtypes = [c_vp, c_i]
        gp.GdipGraphicsClear.argtypes = [c_vp, c_u]
        gp.GdipCreateSolidFill.argtypes = [c_u, ctypes.POINTER(c_vp)]
        gp.GdipDeleteBrush.argtypes = [c_vp]
        gp.GdipCreatePen1.argtypes = [c_u, c_f, c_i, ctypes.POINTER(c_vp)]
        gp.GdipDeletePen.argtypes = [c_vp]
        gp.GdipCreatePath.argtypes = [c_i, ctypes.POINTER(c_vp)]
        gp.GdipDeletePath.argtypes = [c_vp]
        gp.GdipAddPathArc.argtypes = [c_vp, c_f, c_f, c_f, c_f, c_f, c_f]
        gp.GdipClosePathFigure.argtypes = [c_vp]
        gp.GdipFillPath.argtypes = [c_vp, c_vp, c_vp]
        gp.GdipDrawPath.argtypes = [c_vp, c_vp, c_vp]
        gp.GdipFillEllipse.argtypes = [c_vp, c_vp, c_f, c_f, c_f, c_f]
        gp.GdipDrawEllipse.argtypes = [c_vp, c_vp, c_f, c_f, c_f, c_f]
        gp.GdipDrawArc.argtypes = [c_vp, c_vp, c_f, c_f, c_f, c_f, c_f, c_f]
        gp.GdipDrawLine.argtypes = [c_vp, c_vp, c_f, c_f, c_f, c_f]
        gp.GdipCreateFontFamilyFromName.argtypes = [wintypes.LPCWSTR, c_vp, ctypes.POINTER(c_vp)]
        gp.GdipDeleteFontFamily.argtypes = [c_vp]
        gp.GdipCreateFont.argtypes = [c_vp, c_f, c_i, c_i, ctypes.POINTER(c_vp)]
        gp.GdipDeleteFont.argtypes = [c_vp]
        gp.GdipCreateStringFormat.argtypes = [c_i, wintypes.WORD, ctypes.POINTER(c_vp)]
        gp.GdipDeleteStringFormat.argtypes = [c_vp]
        gp.GdipSetStringFormatAlign.argtypes = [c_vp, c_i]
        gp.GdipSetStringFormatLineAlign.argtypes = [c_vp, c_i]
        gp.GdipDrawString.argtypes = [c_vp, wintypes.LPCWSTR, c_i, c_vp, ctypes.POINTER(_RectF), c_vp, c_vp]

    def _fill_circle(self, gr, argb: int, cx: float, cy: float, r: float) -> None:
        br = ctypes.c_void_p()
        self._gp.GdipCreateSolidFill(argb, ctypes.byref(br))
        self._gp.GdipFillEllipse(gr, br, cx - r, cy - r, r * 2, r * 2)
        self._gp.GdipDeleteBrush(br)

    def _stroke_circle(self, gr, argb: int, width: float, cx: float, cy: float, r: float) -> None:
        pen = ctypes.c_void_p()
        self._gp.GdipCreatePen1(argb, width, 2, ctypes.byref(pen))
        self._gp.GdipDrawEllipse(gr, pen, cx - r, cy - r, r * 2, r * 2)
        self._gp.GdipDeletePen(pen)

    def _draw_text(self, gr, text: str, font, argb: int, cx: float, cy: float, w: float, h: float) -> None:
        br = ctypes.c_void_p()
        self._gp.GdipCreateSolidFill(argb, ctypes.byref(br))
        rc = _RectF(cx - w / 2, cy - h / 2, w, h)
        self._gp.GdipDrawString(gr, text, len(text), font, ctypes.byref(rc), self._sfmt, br)
        self._gp.GdipDeleteBrush(br)

    def _draw_sector(
        self,
        gr,
        cx: float,
        cy: float,
        r_in: float,
        r_out: float,
        start_deg: float,
        sweep_deg: float,
        fill_argb: int,
        border_argb: int,
        accent_t: float,
    ) -> None:
        path = ctypes.c_void_p()
        self._gp.GdipCreatePath(0, ctypes.byref(path))
        self._gp.GdipAddPathArc(path, cx - r_out, cy - r_out, r_out * 2, r_out * 2, start_deg, sweep_deg)
        self._gp.GdipAddPathArc(path, cx - r_in, cy - r_in, r_in * 2, r_in * 2, start_deg + sweep_deg, -sweep_deg)
        self._gp.GdipClosePathFigure(path)

        br = ctypes.c_void_p()
        self._gp.GdipCreateSolidFill(fill_argb, ctypes.byref(br))
        self._gp.GdipFillPath(gr, br, path)
        self._gp.GdipDeleteBrush(br)

        pen = ctypes.c_void_p()
        self._gp.GdipCreatePen1(border_argb, 1.2, 2, ctypes.byref(pen))
        self._gp.GdipDrawPath(gr, pen, path)
        self._gp.GdipDeletePen(pen)
        self._gp.GdipDeletePath(path)

        if accent_t > 0.05:
            rim_alpha = int(235 * accent_t) & 0xFF
            rim_pen = ctypes.c_void_p()
            self._gp.GdipCreatePen1((rim_alpha << 24) | 0x34D399, 3.0, 2, ctypes.byref(rim_pen))
            r_rim = r_out - 1.5
            self._gp.GdipDrawArc(gr, rim_pen, cx - r_rim, cy - r_rim, r_rim * 2, r_rim * 2, start_deg + 2, sweep_deg - 4)
            self._gp.GdipDeletePen(rim_pen)

    def render_to_layered_hwnd(self, hwnd: int, left: int, top: int, state: RingAnimState) -> None:
        if not self._ready or not hwnd:
            return
        gr = ctypes.c_void_p()
        self._gp.GdipCreateFromHDC(self._mem_dc, ctypes.byref(gr))
        self._gp.GdipSetSmoothingMode(gr, 4)
        self._gp.GdipSetTextRenderingHint(gr, 4)
        self._gp.GdipGraphicsClear(gr, 0x00000000)

        cx = cy = self.size / 2.0

        if state.armed_invisible:
            self._fill_circle(gr, 0x01000000, cx, cy, OUTER_RADIUS + 8)
            master_alpha = 255
        elif state.is_done:
            fade = 1.0 if state.done_t < 0.65 else max(0.0, 1.0 - (state.done_t - 0.65) / 0.35)
            scale = lerp(0.92, 1.0, min(1.0, state.done_t * 4.0))
            r = 56.0 * scale
            self._fill_circle(gr, 0x26000000, cx, cy + 4, r + 8)
            self._fill_circle(gr, 0xF016161A, cx, cy, r)
            self._stroke_circle(gr, 0xFF34D399, 2.8, cx, cy, r - 2)
            pen = ctypes.c_void_p()
            self._gp.GdipCreatePen1(0xFF34D399, 3.2, 2, ctypes.byref(pen))
            self._gp.GdipDrawLine(gr, pen, cx - 12, cy - 6, cx - 3, cy + 3)
            self._gp.GdipDrawLine(gr, pen, cx - 3, cy + 3, cx + 14, cy - 14)
            self._gp.GdipDeletePen(pen)
            self._draw_text(gr, state.done_text[:18], self._font_hub, 0xFFECECEF, cx, cy + 22, 108, 22)
            master_alpha = int(255 * fade)
        else:
            scale = lerp(0.74, 1.0, ease_out_back(state.open_t))
            master_alpha = int(255 * min(1.0, state.open_t * 1.8))

            self._fill_circle(gr, 0x01000000, cx, cy, OUTER_RADIUS + 14)
            self._fill_circle(gr, 0x16000000, cx, cy + 5, (OUTER_RADIUS + 10) * scale)
            self._fill_circle(gr, 0x24000000, cx, cy + 3, (OUTER_RADIUS + 4) * scale)

            r_in = INNER_RADIUS * scale
            for sid in SLICES:
                ht = state.hover_t[sid]
                r_out = (OUTER_RADIUS + HOVER_EXPAND_PX * ht) * scale
                start = SLICE_START_DEG[sid] + SLICE_GAP_DEG / 2.0
                sweep = 90.0 - SLICE_GAP_DEG
                fill = lerp_argb((238, 22, 22, 26), (250, 244, 244, 246), ht)
                border = lerp_argb((42, 255, 255, 255), (90, 255, 255, 255), ht)
                txt_col = lerp_argb((255, 236, 236, 239), (255, 14, 14, 16), ht)
                self._draw_sector(gr, cx, cy, r_in, r_out, start, sweep, fill, border, ht)

                mid_rad = math.radians(SLICE_START_DEG[sid] + 45.0)
                r_mid = (r_in + r_out) / 2.0
                lx = cx + math.cos(mid_rad) * r_mid
                ly = cy + math.sin(mid_rad) * r_mid
                self._draw_text(gr, SLICE_LABELS[sid], self._font_slice, txt_col, lx, ly, 86, 28)

            hub_r = (INNER_RADIUS - 3.0) * scale
            self._fill_circle(gr, 0xEC0E0E10, cx, cy, hub_r)
            self._stroke_circle(gr, 0x38FFFFFF, 1.2, cx, cy, hub_r)
            hub_txt = f"{state.file_count} files" if state.active_slice == "cancel" and state.file_count > 1 else (
                "1 file" if state.active_slice == "cancel" and state.file_count == 1 else (
                    "Cancel" if state.active_slice == "cancel" else SLICE_LABELS[state.active_slice]
                )
            )
            hub_col = 0xFF8B8B96 if state.active_slice == "cancel" else 0xFF34D399
            self._draw_text(gr, hub_txt, self._font_hub, hub_col, cx, cy, hub_r * 1.9, 24)

        self._gp.GdipDeleteGraphics(gr)

        pt_dst = wintypes.POINT(left, top)
        pt_src = wintypes.POINT(0, 0)
        sz = wintypes.SIZE(self.size, self.size)
        blend = _BLENDFUNCTION(0, 0, max(0, min(255, master_alpha)), 1)
        self._user32.UpdateLayeredWindow(
            hwnd, self._screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz),
            self._mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), 2,
        )

    def close(self) -> None:
        if not self._ready:
            return
        self._ready = False
        self._gp.GdipDeleteStringFormat(self._sfmt)
        self._gp.GdipDeleteFont(self._font_slice)
        self._gp.GdipDeleteFont(self._font_hub)
        self._gp.GdipDeleteFontFamily(self._font_family)
        self._gdi32.SelectObject(self._mem_dc, self._old_bmp)
        self._gdi32.DeleteObject(self._hbmp)
        self._gdi32.DeleteDC(self._mem_dc)
        self._user32.ReleaseDC(None, self._screen_dc)
        self._gp.GdiplusShutdown(self._token)
