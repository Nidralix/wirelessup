#!/usr/bin/env python3
"""WirelessUP — Portable LAN file transfer & daily companion. -Lana Auburnwood"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import mimetypes
import os
import queue
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

import discovery
import patcher
import qr_svg
import updater
import usb_bridge
import win_native
from transfer import (
    DEFAULT_CHUNK_SIZE,
    SOCKET_BUF_SIZE,
    STREAM_BUF_SIZE,
    TMP_DIR_NAME,
    ChunkedUploadManager,
    ClipboardStore,
    EventHub,
    PhoneNotifStore,
    ShareRegistry,
    ShelfQueue,
    TransferHistory,
    TrustedDeviceStore,
    is_dir_writable,
    load_config,
    pack_paths_to_zip,
    safe_resolve,
    save_config,
    unique_dest_path,
)

def ensure_stdio_streams() -> None:
    """Prevent AttributeError crashes when running windowless under pythonw / --noconsole."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    log_path = Path(tempfile.gettempdir()) / "wirelessup.log"
    try:
        fh = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        fh = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = fh
    if sys.stderr is None:
        sys.stderr = fh


for _stream in (sys.stdout, sys.stderr):
    if _stream and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

VERSION = "7.0.1"
RELEASE_TYPE = "small"
SHELL_MAJOR = patcher.SHELL_MAJOR
WATERMARK = "-Lana Auburnwood"
PWA_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#16161a"/>'
    '<path d="M20 34l12-14 12 14h-8v12h-8V34z" fill="#f4f4f6"/>'
    '<circle cx="48" cy="16" r="5" fill="#34d399"/></svg>'
)


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_resource_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else get_app_dir()


APP_DIR = get_app_dir()
RESOURCE_DIR = get_resource_dir()
DEFAULT_CONFIG_FILE = APP_DIR / "config.json"
DEFAULT_STATE_FILE = Path(tempfile.gettempdir()) / "wirelessup.json"


@dataclass
class AppState:
    receive_dir: Path
    share_dir: Path
    last_pick_dir: Path
    config_path: Path
    port: int
    ips: list[str]
    local_token: str
    shares: ShareRegistry
    events: EventHub
    uploads: ChunkedUploadManager
    clipboard: ClipboardStore
    shelf: ShelfQueue
    auto_copy_clipboard: bool
    drag_enabled: bool
    ui_html: str
    auto_push_clipboard: bool = True
    auto_open_received: bool = True
    open_app_mode: str = "explorer"
    open_app_path: str = ""
    skipped_version: str = ""
    last_seen_version: str = ""
    last_tour_major_version: int = 0
    last_tour_tag: str = ""
    require_pairing: bool = True
    usb_tunnel_enabled: bool = True
    auto_open_url: bool = False
    auto_copy_otp: bool = True
    usb_serials: list[str] | None = None
    devices: TrustedDeviceStore | None = None
    history: TransferHistory | None = None
    phone_notifs: PhoneNotifStore | None = None
    lang: str = "en"
    last_clipboard_seq: int = 0
    last_auto_open_ts: float = 0.0
    updater: updater.VersionManager | None = None
    patcher: patcher.PatchManager | None = None
    active_patch_tag: str = ""
    staged_patch_tag: str = ""
    active_legacy_uploads: int = 0
    wake_lock: win_native.WakeLockController | None = None
    on_notify: Callable[[str, str], None] | None = None
    on_request_exit: Callable[[], None] | None = None

    def effective_version(self) -> str:
        if self.active_patch_tag and self.patcher is not None:
            mf = self.patcher.read_manifest(self.active_patch_tag)
            ver = str(mf.get("version") or "").strip().lstrip("vV")
            if ver:
                return ver
        return VERSION

    def effective_release_type(self) -> str:
        if self.active_patch_tag and self.patcher is not None:
            mf = self.patcher.read_manifest(self.active_patch_tag)
            rt = str(mf.get("release_type") or "").strip().lower()
            if rt in ("major", "small"):
                return rt
        return RELEASE_TYPE

    def has_active_transfers(self) -> bool:
        if self.active_legacy_uploads > 0:
            return True
        if self.devices is not None and self.devices.list_pending():
            return True
        tmp_dir = self.uploads.tmp_dir
        if tmp_dir.is_dir():
            now = time.time()
            for p in tmp_dir.glob("*.part.json"):
                try:
                    if (now - p.stat().st_mtime) < 120.0:
                        return True
                except OSError:
                    pass
        return False

    def persist_config(self) -> None:
        save_config(self.config_path, {
            "receive_dir": str(self.receive_dir),
            "share_dir": str(self.share_dir),
            "last_pick_dir": str(self.last_pick_dir),
            "auto_copy_clipboard": self.auto_copy_clipboard,
            "auto_push_clipboard": self.auto_push_clipboard,
            "auto_open_received": self.auto_open_received,
            "open_app_mode": self.open_app_mode,
            "open_app_path": self.open_app_path,
            "skipped_version": self.skipped_version,
            "last_seen_version": self.last_seen_version,
            "last_tour_major_version": self.last_tour_major_version,
            "last_tour_tag": self.last_tour_tag,
            "require_pairing": self.require_pairing,
            "trusted_devices": self.devices.export_for_config() if self.devices else [],
            "usb_tunnel_enabled": self.usb_tunnel_enabled,
            "auto_open_url": self.auto_open_url,
            "auto_copy_otp": self.auto_copy_otp,
            "drag_enabled": self.drag_enabled,
            "lang": self.lang,
        })

    def trigger_auto_open(self, path: Path, cooldown_sec: float = 2.0) -> bool:
        if not self.auto_open_received:
            return False
        now = time.monotonic()
        if self.last_auto_open_ts and (now - self.last_auto_open_ts) < cooldown_sec:
            return False
        self.last_auto_open_ts = now
        return win_native.open_received_file(
            path,
            mode=self.open_app_mode,
            custom_exe=self.open_app_path,
        )


def get_lan_ips() -> list[str]:
    """Detect active LAN IPv4 addresses, excluding loopback and 169.254.* APIPA."""
    ips: list[str] = []

    for probe in (("1.1.1.1", 80), ("10.255.255.255", 1)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(probe)
                ip = s.getsockname()[0]
                if not ip.startswith(("127.", "169.254.")) and ip not in ips:
                    ips.append(ip)
                    break
        except OSError:
            pass

    try:
        _, _, host_ips = socket.gethostbyname_ex(socket.gethostname())
        for ip in host_ips:
            if not ip.startswith(("127.", "169.254.")) and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    return ips if ips else ["127.0.0.1"]


def _picker_cmd(flag: str, initial_dir: str = "", frozen: bool | None = None) -> list[str]:
    is_frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    base = [sys.executable] if is_frozen else [sys.executable, str(Path(__file__).resolve())]
    cmd = base + [flag]
    if initial_dir:
        cmd.append(initial_dir)
    return cmd


def _run_picker_helper(flag: str, initial_dir: str = "") -> int:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    init = initial_dir if (initial_dir and Path(initial_dir).is_dir()) else None
    if flag == "--_pick-files":
        result = list(filedialog.askopenfilenames(title="Choose files to send to Phone", initialdir=init))
        print(json.dumps(result))
    elif flag == "--_pick-exe":
        chosen = filedialog.askopenfilename(
            title="Choose app to open received files",
            initialdir=init,
            filetypes=[("Applications (*.exe)", "*.exe"), ("All files", "*.*")],
        )
        print(json.dumps(chosen or ""))
    else:
        chosen = filedialog.askdirectory(title="Choose folder", initialdir=init)
        print(json.dumps(chosen or ""))
    root.destroy()
    return 0


def pick_local_files_dialog(initial_dir: str = "") -> list[str]:
    proc = subprocess.run(
        _picker_cmd("--_pick-files", initial_dir),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def pick_local_dir_dialog(initial_dir: str = "") -> str:
    proc = subprocess.run(
        _picker_cmd("--_pick-dir", initial_dir),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return ""
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        return data if isinstance(data, str) else ""
    except json.JSONDecodeError:
        return ""


def pick_local_exe_dialog(initial_dir: str = "") -> str:
    proc = subprocess.run(
        _picker_cmd("--_pick-exe", initial_dir),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return ""
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        return data if isinstance(data, str) else ""
    except json.JSONDecodeError:
        return ""


def push_laptop_clipboard(state: AppState) -> dict:
    """Push Windows clipboard screenshot/image (PNG) or text to HP."""
    png = win_native.clipboard_get_png()
    if png:
        digest = hashlib.sha1(png).hexdigest()[:16]
        clip_dir = Path(tempfile.gettempdir()) / "wirelessup_clips"
        clip_dir.mkdir(parents=True, exist_ok=True)
        dest = unique_dest_path(clip_dir, "screenshot.png")
        dest.write_bytes(png)
        added = state.shares.add_paths([dest])
        img_url = added[0]["url"] if added else ""
        clip_item = state.clipboard.add_image(dest.name, img_url, len(png), digest=digest, source="laptop")
        clip_items = state.clipboard.list_items()
        state.events.publish("clipboard", {"items": clip_items})
        return {"kind": "image", "added": added, "clip_item": clip_item, "clip_items": clip_items}
    text = win_native.clipboard_get_text().strip()
    if not text:
        return {"kind": "empty"}
    item = state.clipboard.add(text, source="laptop")
    items = state.clipboard.list_items()
    state.events.publish("clipboard", {"items": items})
    return {"kind": "text", "item": item, "items": items}


class LaptopClipboardMonitor:
    """Watches Windows clipboard sequence number and auto-pushes text/images when toggled ON."""

    def __init__(self, state: AppState, poll_sec: float = 0.35) -> None:
        self._state = state
        self._poll_sec = poll_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if sys.platform != "win32" or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WirelessUP-ClipMon")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        last_seq = win_native.get_clipboard_seq()
        while not self._stop.is_set():
            self._stop.wait(self._poll_sec)
            if self._stop.is_set():
                break
            seq = win_native.get_clipboard_seq()
            if seq == 0 or seq == last_seq:
                continue
            last_seq = seq
            if not self._state.auto_push_clipboard:
                continue
            if seq == self._state.last_clipboard_seq:
                continue
            # Give source app (Chrome / Snipping Tool / Explorer) a brief window to finish writing
            self._stop.wait(0.06)
            if self._stop.is_set():
                break
            try:
                res = push_laptop_clipboard(self._state)
                if res.get("kind") == "empty":
                    self._stop.wait(0.15)
                    if not self._stop.is_set():
                        push_laptop_clipboard(self._state)
            except Exception:
                pass


def _batch_label(paths: list[Path]) -> str:
    return time.strftime("Batch_%H%M") if len(paths) >= 2 else ""


def _record_sent_history(state: AppState, paths: list[Path]) -> None:
    if not state.history:
        return
    changed = False
    for p in paths:
        try:
            rp = Path(p).resolve()
            if rp.is_file():
                state.history.record("pc_to_phone", rp.name, rp.stat().st_size, 0.0, path=str(rp), scope="share")
                changed = True
        except OSError:
            pass
    if changed:
        state.events.publish("history", {"items": state.history.list_items()})


def execute_drop_action(state: AppState, action: str, paths: list[Path]) -> str:
    """Execute a Drop Ring / Shelf action (send, zip, shelf, qr) and return status text."""
    if action == "qr":
        webbrowser.open(f"http://127.0.0.1:{state.port}")
        return "Dashboard opened"
    if action == "shelf":
        added = state.shelf.add_paths(paths)
        state.events.publish("shelf", {"items": state.shelf.list_items()})
        return f"Added to Shelf ({len(added)})"
    if action == "zip":
        zip_dir = Path(tempfile.gettempdir()) / "wirelessup_zips"
        out_zip = pack_paths_to_zip(paths, zip_dir)
        state.shares.add_paths([out_zip])
        state.events.publish("inbox", {"items": state.shares.list_items()})
        return f"Zipped & sent: {out_zip.name}"
    if action == "send":
        files = [p for p in paths if p.is_file()]
        dirs = [p for p in paths if p.is_dir()]
        to_share = list(files)
        if dirs:
            zip_dir = Path(tempfile.gettempdir()) / "wirelessup_zips"
            for d in dirs:
                to_share.append(pack_paths_to_zip([d], zip_dir, name_hint=d.name))
        added = state.shares.add_paths(to_share, batch=_batch_label(to_share))
        if added:
            _record_sent_history(state, to_share)
            state.events.publish("inbox", {"items": state.shares.list_items()})
            return f"Sent to Phone ({len(added)})"
    return ""


class FastThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self):
        # Set buffer hints on the listening socket BEFORE listen()/accept()
        # so accepted Windows sockets preserve OS Dynamic TCP Auto-Tuning.
        for opt in (socket.SO_RCVBUF, socket.SO_SNDBUF):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, opt, SOCKET_BUF_SIZE)
            except OSError:
                pass
        super().server_bind()

    def get_request(self):
        conn, addr = super().get_request()
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        return conn, addr


class WirelessUPHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    rbufsize = STREAM_BUF_SIZE

    def __init__(self, *args, state: AppState, **kwargs):
        self.state = state
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        msg = format % args
        if "/api/upload/chunk" in msg and " 200 " in msg:
            return
        err = sys.stderr
        if err is not None:
            try:
                err.write(f"[{self.client_address[0]}] {msg}\n")
            except Exception:
                pass

    def _is_local_client(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _is_authorized_local(self) -> bool:
        if not self._is_local_client():
            return False
        token = self.headers.get("X-Local-Token", "")
        return secrets.compare_digest(token, self.state.local_token)

    def _require_remote_auth(self, query: dict | None = None) -> bool:
        if self._is_local_client() or not self.state.require_pairing:
            return True
        tok = self.headers.get("X-Device-Token", "").strip()
        if not tok and query:
            tok = query.get("dt", [""])[0].strip()
        if self.state.devices and self.state.devices.is_valid_token(tok, self.client_address[0]):
            return True
        self._json_response({"error": "pairing_required", "pairing_required": True}, status=401, close=True)
        return False

    def _scope_root(self, scope: str) -> Path:
        return self.state.share_dir if scope == "share" else self.state.receive_dir

    def _read_json_body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if length <= 0 or length > 1024 * 1024:
            return None
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _read_exact_mv(self, length: int) -> memoryview:
        buf = bytearray(length)
        mv = memoryview(buf)
        got = 0
        while got < length:
            n = self.rfile.readinto(mv[got:])
            if not n:
                break
            got += n
        return mv[:got]

    def _read_exact(self, length: int) -> bytes:
        return bytes(self._read_exact_mv(length))

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        inline = query.get("inline", ["0"])[0] == "1"
        if parsed.path == "/api/download":
            scope = query.get("scope", ["receive"])[0]
            target = safe_resolve(self._scope_root(scope), query.get("path", [""])[0])
            self._stream_file(target, head_only=True, inline=inline)
        elif parsed.path.startswith("/api/shared/"):
            token = urllib.parse.unquote(parsed.path[len("/api/shared/") :])
            self._stream_file(self.state.shares.get_path(token), head_only=True, inline=inline)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/health":
            self._json_response({
                "ok": True,
                "version": self.state.effective_version(),
                "active_patch_tag": self.state.active_patch_tag,
                "staged_patch_tag": self.state.staged_patch_tag,
            })
        elif parsed.path == "/manifest.json":
            self._json_response({
                "name": "WirelessUP",
                "short_name": "WirelessUP",
                "start_url": "/",
                "display": "standalone",
                "background_color": "#0e0e10",
                "theme_color": "#16161a",
                "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
            })
        elif parsed.path == "/icon.svg":
            body = PWA_ICON_SVG.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/info":
            self._handle_info()
        elif parsed.path == "/api/pair/status":
            self._handle_pair_status(query.get("id", [""])[0])
        elif parsed.path == "/api/devices":
            self._handle_devices_get()
        elif parsed.path == "/api/history":
            if self._require_remote_auth(query):
                self._json_response({"items": self.state.history.list_items() if self.state.history else []})
        elif parsed.path == "/api/phone-notif":
            if self._require_remote_auth(query):
                self._json_response({"items": self.state.phone_notifs.list_items() if self.state.phone_notifs else []})
        elif parsed.path == "/api/list":
            if self._require_remote_auth(query):
                scope = query.get("scope", ["receive"])[0]
                self._handle_list(query.get("path", [""])[0], scope=scope)
        elif parsed.path == "/api/inbox":
            if self._require_remote_auth(query):
                self._json_response({"items": self.state.shares.list_items()})
        elif parsed.path == "/api/clipboard":
            if self._require_remote_auth(query):
                self._json_response({"items": self.state.clipboard.list_items()})
        elif parsed.path == "/api/shelf":
            if self._require_remote_auth(query):
                self._json_response({"items": self.state.shelf.list_items()})
        elif parsed.path == "/api/updates":
            self._handle_updates_get()
        elif parsed.path.startswith("/api/updates/apk/"):
            if self._require_remote_auth(query):
                tag = urllib.parse.unquote(parsed.path[len("/api/updates/apk/") :])
                self._handle_updates_apk_download(tag)
        elif parsed.path.startswith("/api/updates/patch/android/"):
            if self._require_remote_auth(query):
                tag = urllib.parse.unquote(parsed.path[len("/api/updates/patch/android/") :])
                self._handle_updates_android_patch_download(tag)
        elif parsed.path == "/api/download":
            if self._require_remote_auth(query):
                scope = query.get("scope", ["receive"])[0]
                inline = query.get("inline", ["0"])[0] == "1"
                target = safe_resolve(self._scope_root(scope), query.get("path", [""])[0])
                self._stream_file(target, head_only=False, inline=inline)
        elif parsed.path.startswith("/api/shared/"):
            if self._require_remote_auth(query):
                inline = query.get("inline", ["0"])[0] == "1"
                token = urllib.parse.unquote(parsed.path[len("/api/shared/") :])
                self._stream_file(self.state.shares.get_path(token), head_only=False, inline=inline)
        elif parsed.path == "/api/events":
            if self._require_remote_auth(query):
                self._handle_sse()
        else:
            self._serve_ui()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/pair/request":
            self._handle_pair_request()
        elif parsed.path == "/api/pair/verify":
            self._handle_pair_verify()
        elif parsed.path == "/api/pair/approve":
            self._handle_pair_approve()
        elif parsed.path == "/api/upload/init":
            if self._require_remote_auth(query):
                self._handle_upload_init()
        elif parsed.path == "/api/upload/complete":
            if self._require_remote_auth(query):
                self._handle_upload_complete()
        elif parsed.path == "/api/upload":
            if self._require_remote_auth(query):
                self._handle_legacy_upload(query.get("path", [""])[0])
        elif parsed.path == "/api/pick-local":
            self._handle_pick_local()
        elif parsed.path == "/api/share-local":
            self._handle_share_local()
        elif parsed.path == "/api/pick-dir":
            self._handle_pick_dir()
        elif parsed.path == "/api/set-dir":
            self._handle_set_dir()
        elif parsed.path == "/api/pick-open-app":
            self._handle_pick_open_app()
        elif parsed.path == "/api/open-file":
            self._handle_open_file()
        elif parsed.path == "/api/clipboard":
            if self._require_remote_auth(query):
                self._handle_clipboard_post()
        elif parsed.path == "/api/clipboard/image":
            if self._require_remote_auth(query):
                self._handle_clipboard_image_post()
        elif parsed.path == "/api/clipboard/push-local":
            self._handle_clipboard_push_local()
        elif parsed.path == "/api/shelf":
            self._handle_shelf_add()
        elif parsed.path == "/api/shelf/send":
            self._handle_shelf_dispatch(zip_all=False)
        elif parsed.path == "/api/shelf/zip-send":
            self._handle_shelf_dispatch(zip_all=True)
        elif parsed.path == "/api/history/resend":
            self._handle_history_resend()
        elif parsed.path == "/api/remote":
            if self._require_remote_auth(query):
                self._handle_remote()
        elif parsed.path == "/api/phone-notif":
            if self._require_remote_auth(query):
                self._handle_phone_notif_post()
        elif parsed.path == "/api/settings":
            self._handle_settings()
        elif parsed.path == "/api/updates/check":
            self._handle_updates_check()
        elif parsed.path == "/api/updates/stay":
            self._handle_updates_stay()
        elif parsed.path == "/api/updates/apply":
            self._handle_updates_apply()
        elif parsed.path == "/api/updates/apply-staged":
            self._handle_updates_apply_staged()
        elif parsed.path == "/api/updates/push-android":
            self._handle_updates_push_android()
        elif parsed.path == "/api/tour/complete":
            self._handle_tour_complete()
        else:
            self._json_error(404, "Not found", close=True)

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/api/upload/chunk":
            if self._require_remote_auth(query):
                self._handle_upload_chunk(query)
        else:
            self._json_error(404, "Not found", close=True)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/api/inbox":
            if not self._is_authorized_local():
                self._json_error(403, "Forbidden", close=True)
                return
            token = query.get("id", [""])[0]
            if token:
                self.state.shares.remove(token)
            else:
                self.state.shares.clear()
            items = self.state.shares.list_items()
            self.state.events.publish("inbox", {"items": items})
            self._json_response({"items": items})
        elif parsed.path == "/api/clipboard":
            if not self._is_authorized_local():
                self._json_error(403, "Forbidden", close=True)
                return
            cid = query.get("id", [""])[0]
            if cid:
                self.state.clipboard.remove(cid)
            else:
                self.state.clipboard.clear()
            items = self.state.clipboard.list_items()
            self.state.events.publish("clipboard", {"items": items})
            self._json_response({"items": items})
        elif parsed.path == "/api/shelf":
            if not self._is_authorized_local():
                self._json_error(403, "Forbidden", close=True)
                return
            sid = query.get("id", [""])[0]
            if sid:
                self.state.shelf.remove(sid)
            else:
                self.state.shelf.clear()
            items = self.state.shelf.list_items()
            self.state.events.publish("shelf", {"items": items})
            self._json_response({"items": items})
        elif parsed.path == "/api/devices":
            if not self._is_authorized_local():
                self._json_error(403, "Forbidden", close=True)
                return
            did = query.get("id", [""])[0]
            if self.state.devices:
                if did:
                    self.state.devices.forget(did)
                else:
                    self.state.devices.forget_all()
                self.state.persist_config()
            payload = {
                "require_pairing": self.state.require_pairing,
                "devices": self.state.devices.list_devices() if self.state.devices else [],
                "pending": self.state.devices.list_pending() if self.state.devices else [],
            }
            self.state.events.publish("devices_changed", payload)
            self._json_response(payload)
        elif parsed.path == "/api/history":
            if not self._is_authorized_local():
                self._json_error(403, "Forbidden", close=True)
                return
            hid = query.get("id", [""])[0]
            if self.state.history:
                if hid:
                    self.state.history.remove(hid)
                else:
                    self.state.history.clear()
            items = self.state.history.list_items() if self.state.history else []
            self.state.events.publish("history", {"items": items})
            self._json_response({"items": items})
        elif parsed.path == "/api/phone-notif":
            if not self._is_authorized_local():
                self._json_error(403, "Forbidden", close=True)
                return
            if self.state.phone_notifs:
                self.state.phone_notifs.clear()
            self.state.events.publish("phone_notif", {"items": []})
            self._json_response({"items": []})
        else:
            self._json_error(404, "Not found")

    def _serve_ui(self):
        is_local = self._is_local_client()
        rendered = (
            self.state.ui_html
            .replace("__LOCAL_TOKEN__", json.dumps(self.state.local_token if is_local else ""))
            .replace("__IS_LOCAL__", "true" if is_local else "false")
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(rendered)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(rendered)

    def _handle_info(self):
        ips = get_lan_ips()
        self.state.ips = ips
        urls = [f"http://{ip}:{self.state.port}" for ip in ips]
        qr_svgs = {}
        for url in urls:
            try:
                qr_svgs[url] = qr_svg.to_svg(url, module_px=6)
            except ValueError:
                qr_svgs[url] = ""
        eff_ver = self.state.effective_version()
        eff_rt = self.state.effective_release_type()
        auto_tour = updater.determine_tour_trigger(
            eff_ver,
            self.state.last_tour_major_version,
            eff_rt,
            self.state.last_tour_tag,
        )
        self._json_response({
            "version": eff_ver,
            "release_type": eff_rt,
            "shell_major": SHELL_MAJOR,
            "active_patch_tag": self.state.active_patch_tag,
            "staged_patch_tag": self.state.staged_patch_tag,
            "last_seen_version": self.state.last_seen_version,
            "last_tour_major_version": self.state.last_tour_major_version,
            "last_tour_tag": self.state.last_tour_tag,
            "auto_tour": auto_tour,
            "watermark": WATERMARK,
            "receive_dir": str(self.state.receive_dir),
            "share_dir": str(self.state.share_dir),
            "auto_copy_clipboard": self.state.auto_copy_clipboard,
            "auto_push_clipboard": self.state.auto_push_clipboard,
            "auto_open_received": self.state.auto_open_received,
            "open_app_mode": self.state.open_app_mode,
            "open_app_path": self.state.open_app_path,
            "require_pairing": self.state.require_pairing,
            "usb_tunnel_enabled": self.state.usb_tunnel_enabled,
            "auto_open_url": self.state.auto_open_url,
            "auto_copy_otp": self.state.auto_copy_otp,
            "usb_serials": list(self.state.usb_serials or []),
            "detected_apps": win_native.detect_windows_apps(),
            "drag_enabled": self.state.drag_enabled,
            "lang": self.state.lang,
            "port": self.state.port,
            "urls": urls,
            "qr_svgs": qr_svgs,
            "chunk_size": DEFAULT_CHUNK_SIZE,
        })

    def _handle_list(self, rel_path: str, scope: str = "receive"):
        root = self._scope_root(scope)
        target = safe_resolve(root, rel_path)
        if target is None or not target.is_dir():
            self._json_error(404, "Directory not found")
            return
        items = []
        try:
            for entry in sorted(target.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
                if entry.name == TMP_DIR_NAME:
                    continue
                try:
                    stat = entry.stat()
                except OSError:
                    continue
                items.append({
                    "name": entry.name,
                    "size": stat.st_size if entry.is_file() else None,
                    "is_dir": entry.is_dir(),
                    "modified": int(stat.st_mtime),
                })
        except PermissionError:
            pass

        rel = str(target.relative_to(root)).replace("\\", "/")
        if rel == ".":
            rel = ""
        self._json_response({"scope": scope, "path": rel, "root_name": root.name, "files": items})

    def _apply_dir_change(self, target: str, path_str: str) -> tuple[bool, str]:
        if target not in ("receive", "share"):
            return False, "Target harus 'receive' atau 'share'"
        candidate = Path(path_str).expanduser()
        if not candidate.is_dir():
            return False, "Folder tidak ditemukan"
        resolved = candidate.resolve()
        if target == "receive":
            if not is_dir_writable(resolved):
                return False, "Folder tidak memiliki izin tulis"
            self.state.receive_dir = resolved
            self.state.uploads = ChunkedUploadManager(resolved)
        else:
            self.state.share_dir = resolved
        self.state.persist_config()
        payload = {
            "receive_dir": str(self.state.receive_dir),
            "share_dir": str(self.state.share_dir),
        }
        self.state.events.publish("config_changed", payload)
        self.state.events.publish("files_changed", {"target": target})
        return True, ""

    def _handle_set_dir(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body()
        if not body or not body.get("target") or not body.get("path"):
            self._json_error(400, "Missing target or path", close=True)
            return
        ok, err = self._apply_dir_change(str(body["target"]), str(body["path"]))
        if not ok:
            self._json_error(400, err)
            return
        self._json_response({
            "changed": True,
            "receive_dir": str(self.state.receive_dir),
            "share_dir": str(self.state.share_dir),
        })

    def _handle_pick_dir(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body() or {}
        target = str(body.get("target", "receive"))
        if target not in ("receive", "share"):
            self._json_error(400, "Invalid target")
            return
        initial = str(self.state.receive_dir if target == "receive" else self.state.share_dir)
        chosen = pick_local_dir_dialog(initial)
        if not chosen:
            self._json_response({
                "changed": False,
                "receive_dir": str(self.state.receive_dir),
                "share_dir": str(self.state.share_dir),
            })
            return
        ok, err = self._apply_dir_change(target, chosen)
        if not ok:
            self._json_error(400, err)
            return
        self._json_response({
            "changed": True,
            "receive_dir": str(self.state.receive_dir),
            "share_dir": str(self.state.share_dir),
        })

    def _handle_clipboard_post(self):
        body = self._read_json_body()
        if not body or not isinstance(body.get("text"), str):
            self._json_error(400, "Missing text", close=True)
            return
        source = "laptop" if self._is_local_client() else "phone"
        try:
            item = self.state.clipboard.add(body["text"], source=source)
        except ValueError as e:
            self._json_error(400, str(e))
            return
        if source == "phone" and self.state.auto_copy_clipboard:
            if win_native.clipboard_set_text(item["text"]):
                self.state.last_clipboard_seq = win_native.get_clipboard_seq()
        if source == "phone" and item.get("is_url") and self.state.auto_open_url:
            win_native.open_safe_url(item["text"])
        if source == "phone" and callable(self.state.on_notify):
            self.state.on_notify("Clipboard from Phone", item["text"][:100])
        items = self.state.clipboard.list_items()
        self.state.events.publish("clipboard", {"items": items})
        self._json_response({"item": item, "items": items})

    def _handle_clipboard_image_post(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json_error(400, "Invalid Content-Length", close=True)
            return
        if length <= 0 or length > 25 * 1024 * 1024:
            self._json_error(400, "Image size must be 1B..25MB", close=True)
            return
        raw = self._read_exact(length)
        if len(raw) != length:
            self._json_error(400, "Truncated image body", close=True)
            return

        ctype = (self.headers.get("Content-Type") or "image/png").split(";", 1)[0].strip().lower()
        xname = urllib.parse.unquote(self.headers.get("X-File-Name", "")).strip()
        ext = Path(xname).suffix.lower() if xname else ""
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
            ext = {"image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif", "image/bmp": ".bmp"}.get(ctype, ".png")
        base_name = Path(xname).name if (xname and Path(xname).suffix) else f"clip_image{ext}"

        clip_dir = Path(tempfile.gettempdir()) / "wirelessup_clips"
        clip_dir.mkdir(parents=True, exist_ok=True)
        dest = unique_dest_path(clip_dir, base_name)
        dest.write_bytes(raw)
        digest = hashlib.sha1(raw).hexdigest()[:16]
        source = "laptop" if self._is_local_client() else "phone"

        added = self.state.shares.add_paths([dest])
        img_url = added[0]["url"] if added else ""
        item = self.state.clipboard.add_image(dest.name, img_url, len(raw), digest=digest, source=source)

        if source == "phone" and self.state.auto_copy_clipboard:
            if win_native.clipboard_set_image_file(dest):
                self.state.last_clipboard_seq = win_native.get_clipboard_seq()
        if source == "phone" and callable(self.state.on_notify):
            self.state.on_notify("Clipboard Image from Phone", dest.name)
        items = self.state.clipboard.list_items()
        self.state.events.publish("clipboard", {"items": items})
        self._json_response({"item": item, "items": items})

    def _handle_clipboard_push_local(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        cl = int(self.headers.get("Content-Length", "0") or 0)
        if cl > 0:
            self.rfile.read(cl)
        self._json_response(push_laptop_clipboard(self.state))

    def _handle_shelf_add(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body()
        if not body or not isinstance(body.get("paths"), list):
            self._json_error(400, "Expected {'paths': [...]}", close=True)
            return
        self.state.shelf.add_paths([Path(str(p)) for p in body["paths"]])
        items = self.state.shelf.list_items()
        self.state.events.publish("shelf", {"items": items})
        self._json_response({"items": items})

    def _handle_shelf_dispatch(self, zip_all: bool):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        cl = int(self.headers.get("Content-Length", "0") or 0)
        if cl > 0:
            self.rfile.read(cl)
        paths = self.state.shelf.pop_all_paths()
        if paths:
            execute_drop_action(self.state, "zip" if zip_all else "send", paths)
        self.state.events.publish("shelf", {"items": []})
        self._json_response({"items": [], "inbox": self.state.shares.list_items()})

    def _handle_settings(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body() or {}
        if "auto_copy_clipboard" in body:
            self.state.auto_copy_clipboard = bool(body["auto_copy_clipboard"])
        if "auto_push_clipboard" in body:
            self.state.auto_push_clipboard = bool(body["auto_push_clipboard"])
        if "auto_open_received" in body:
            self.state.auto_open_received = bool(body["auto_open_received"])
        if "open_app_mode" in body:
            mode = str(body["open_app_mode"]).lower()
            if mode in ("explorer", "default_app", "custom"):
                self.state.open_app_mode = mode
        if "open_app_path" in body:
            self.state.open_app_path = str(body["open_app_path"]).strip()
        if "require_pairing" in body:
            self.state.require_pairing = bool(body["require_pairing"])
        if "usb_tunnel_enabled" in body:
            self.state.usb_tunnel_enabled = bool(body["usb_tunnel_enabled"])
        if "auto_open_url" in body:
            self.state.auto_open_url = bool(body["auto_open_url"])
        if "auto_copy_otp" in body:
            self.state.auto_copy_otp = bool(body["auto_copy_otp"])
        if "drag_enabled" in body:
            self.state.drag_enabled = bool(body["drag_enabled"])
        if "lang" in body:
            cand = str(body["lang"]).lower()
            if cand in ("en", "zh", "ko", "id"):
                self.state.lang = cand
        self.state.persist_config()
        payload = {
            "auto_copy_clipboard": self.state.auto_copy_clipboard,
            "auto_push_clipboard": self.state.auto_push_clipboard,
            "auto_open_received": self.state.auto_open_received,
            "open_app_mode": self.state.open_app_mode,
            "open_app_path": self.state.open_app_path,
            "require_pairing": self.state.require_pairing,
            "usb_tunnel_enabled": self.state.usb_tunnel_enabled,
            "auto_open_url": self.state.auto_open_url,
            "auto_copy_otp": self.state.auto_copy_otp,
            "drag_enabled": self.state.drag_enabled,
            "lang": self.state.lang,
        }
        self.state.events.publish("config_changed", payload)
        self._json_response(payload)

    def _handle_pick_open_app(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        cl = int(self.headers.get("Content-Length", "0") or 0)
        if cl > 0:
            self.rfile.read(cl)
        init_dir = str(Path(self.state.open_app_path).parent) if self.state.open_app_path else os.environ.get("ProgramFiles", "")
        chosen = pick_local_exe_dialog(init_dir)
        if not chosen or not Path(chosen).is_file():
            self._json_response({
                "changed": False,
                "open_app_mode": self.state.open_app_mode,
                "open_app_path": self.state.open_app_path,
            })
            return
        self.state.open_app_mode = "custom"
        self.state.open_app_path = str(Path(chosen).resolve())
        self.state.persist_config()
        payload = {
            "changed": True,
            "open_app_mode": self.state.open_app_mode,
            "open_app_path": self.state.open_app_path,
        }
        self.state.events.publish("config_changed", payload)
        self._json_response(payload)

    def _handle_open_file(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body() or {}
        rel = str(body.get("path", ""))
        scope = str(body.get("scope", "receive"))
        target = safe_resolve(self._scope_root(scope), rel)
        if target is None or not target.exists():
            self._json_error(404, "File not found")
            return
        opened = win_native.open_received_file(
            target,
            mode=self.state.open_app_mode,
            custom_exe=self.state.open_app_path,
        )
        self._json_response({"opened": opened, "path": str(target)})

    def _updates_payload(self) -> dict:
        return build_updates_status(self.state)

    def _handle_updates_get(self):
        if self.state.updater is None:
            self._json_error(500, "Updater unavailable")
            return
        self._json_response(self._updates_payload())

    def _handle_updates_check(self):
        cl = int(self.headers.get("Content-Length", "0") or 0)
        if cl > 0:
            self.rfile.read(cl)
        vm = self.state.updater
        if vm is None:
            self._json_error(500, "Updater unavailable")
            return
        vm.fetch_releases(timeout=8.0, silent=False)
        st = self._updates_payload()
        self.state.events.publish("update_status", st)
        self._json_response(st)

    def _handle_updates_stay(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body() or {}
        ver = str(body.get("version", "")).strip()
        self.state.skipped_version = updater.normalize_tag(ver) if ver else ""
        self.state.persist_config()
        st = self._updates_payload()
        self.state.events.publish("update_status", st)
        self._json_response(st)

    def _activate_patch(self, target_tag: str, ui_only: bool) -> dict:
        pm = self.state.patcher
        norm = updater.normalize_tag(target_tag)
        self.state.active_patch_tag = norm
        self.state.staged_patch_tag = pm.get_pending_tag() if pm else ""
        if pm is not None and norm:
            os.environ["WIRELESSUP_PATCH_DIR"] = str((pm.patches_dir / norm).resolve())
            os.environ["WIRELESSUP_ACTIVE_PATCH_TAG"] = norm
        else:
            os.environ.pop("WIRELESSUP_PATCH_DIR", None)
            os.environ.pop("WIRELESSUP_ACTIVE_PATCH_TAG", None)

        eff_ver = self.state.effective_version()
        if self.state.updater is not None:
            self.state.updater.current_version = eff_ver
            self.state.updater.current_tag = updater.normalize_tag(eff_ver)

        if ui_only:
            self.state.ui_html = load_ui_html()
            if pm is not None and norm:
                pm.confirm_boot_healthy(norm)
            payload = {"ok": True, "mode": "ui_hot_reload", "tag": norm, "version": eff_ver}
            self.state.events.publish("patch_applied", payload)
            self.state.events.publish("update_status", self._updates_payload())
            return payload

        if getattr(sys, "frozen", False):
            ok = updater.VersionManager.spawn_clean_relaunch(Path(sys.executable), ["--tray", "--silent"])
            payload = {"ok": ok, "mode": "relaunch", "relaunching": ok, "tag": norm, "version": eff_ver}
            self.state.events.publish("patch_applied", payload)
            if ok and callable(self.state.on_request_exit):
                threading.Timer(0.35, self.state.on_request_exit).start()
            return payload

        payload = {
            "ok": True,
            "mode": "next_launch",
            "relaunching": False,
            "tag": norm,
            "version": eff_ver,
            "message": "Patch promoted; restart WirelessUP to apply Python changes",
        }
        self.state.events.publish("patch_applied", payload)
        self.state.events.publish("update_status", self._updates_payload())
        return payload

    def _handle_updates_apply_staged(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        cl = int(self.headers.get("Content-Length", "0") or 0)
        if cl > 0:
            self.rfile.read(cl)
        pm = self.state.patcher
        if pm is None:
            self._json_error(500, "Patcher unavailable")
            return
        if self.state.has_active_transfers():
            self._json_response(
                {
                    "ok": False,
                    "busy": True,
                    "error": "Transfer or pairing active — patch will apply on next launch",
                },
                status=409,
            )
            return
        pend = pm.get_pending_tag()
        if not pend:
            self._json_error(400, "No staged patch ready")
            return
        prev_tag = self.state.active_patch_tag
        ui_only = _is_ui_only_patch(pm, prev_tag, pend)
        promoted = pm.promote_pending()
        if not promoted:
            self._json_error(400, "Failed to promote staged patch")
            return
        self._json_response(self._activate_patch(promoted, ui_only=ui_only))

    def _handle_updates_apply(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body() or {}
        tag = str(body.get("tag", "")).strip()
        mode = str(body.get("mode", "auto")).strip().lower()
        vm = self.state.updater
        pm = self.state.patcher
        if not tag or vm is None:
            self._json_error(400, "Missing release tag")
            return
        norm = updater.normalize_tag(tag)

        def _emit_progress(done_b: int, total_b: int) -> None:
            pct = int((done_b * 100) / total_b) if total_b > 0 else 0
            self.state.events.publish("patch_progress", {
                "tag": norm,
                "done": done_b,
                "total": total_b,
                "percent": min(100, max(0, pct)),
            })

        # Decide whether to apply as lightweight Small Hot-Patch vs full Major EXE binary swap
        st = self._updates_payload()
        rel = next((r for r in st.get("releases", []) if r["tag"] == norm), None)
        can_patch = (
            mode != "exe"
            and pm is not None
            and not pm.is_broken(norm)
            and (
                (rel is not None and rel.get("can_hot_patch"))
                or (pm.patches_dir / norm / "manifest.json").is_file()
            )
        )
        if can_patch and pm is not None:
            try:
                if not (pm.patches_dir / norm / "manifest.json").is_file():
                    zip_path = vm.download_asset(norm, kind="pc_patch", on_progress=_emit_progress)
                    expected_sha = (rel.get("pc_patch") or {}).get("sha256", "") if rel else ""
                    pm.stage_patch_bytes(norm, zip_path.read_bytes(), expected_sha256=expected_sha)
                prev_tag = self.state.active_patch_tag
                ui_only = _is_ui_only_patch(pm, prev_tag, norm)
                pm.switch_active_patch(norm)
            except Exception as e:
                self._json_error(400, str(e))
                return
            self._json_response(self._activate_patch(norm, ui_only=ui_only))
            return

        try:
            new_exe = vm.download_asset(norm, kind="exe", on_progress=_emit_progress)
        except Exception as e:
            self._json_error(400, str(e))
            return
        if not getattr(sys, "frozen", False):
            self._json_response({
                "ok": True,
                "swapping": False,
                "cached_path": str(new_exe),
                "message": "Downloaded to cache (auto-swap runs in portable EXE mode)",
            })
            return
        vm.cache_current_exe()
        ok = vm.spawn_windows_swap(new_exe, Path(sys.executable), os.getpid(), ["--tray", "--silent"])
        self._json_response({"ok": ok, "swapping": ok, "tag": norm})
        if ok and callable(self.state.on_request_exit):
            threading.Timer(0.35, self.state.on_request_exit).start()

    def _handle_updates_apk_download(self, tag: str):
        vm = self.state.updater
        if vm is None:
            self._json_error(500, "Updater unavailable")
            return
        try:
            apk_path = vm.download_asset(tag, kind="apk")
        except Exception as e:
            self._json_error(404, str(e))
            return
        self._stream_file(apk_path, head_only=False, inline=False)

    def _handle_updates_android_patch_download(self, tag: str):
        vm = self.state.updater
        if vm is None:
            self._json_error(500, "Updater unavailable")
            return
        try:
            patch_path = vm.download_asset(tag, kind="android_patch")
        except Exception as e:
            self._json_error(404, str(e))
            return
        self._stream_file(patch_path, head_only=False, inline=False)

    def _handle_updates_push_android(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body() or {}
        tag = str(body.get("tag", "")).strip()
        vm = self.state.updater
        if not tag or vm is None:
            self._json_error(400, "Missing release tag")
            return
        norm = updater.normalize_tag(tag)
        st = self._updates_payload()
        rel = next((r for r in st.get("releases", []) if r["tag"] == norm), None)
        rel_type = str((rel or {}).get("release_type") or "small")
        lan_patch_url = ""
        lan_apk_url = ""
        size = 0
        try:
            if rel_type == "small" and rel and rel.get("android_patch"):
                p_path = vm.download_asset(norm, kind="android_patch")
                size = p_path.stat().st_size
                lan_patch_url = f"/api/updates/patch/android/{urllib.parse.quote(norm)}"
            else:
                apk_path = vm.download_asset(norm, kind="apk")
                size = apk_path.stat().st_size
                lan_apk_url = f"/api/updates/apk/{urllib.parse.quote(norm)}"
        except Exception as e:
            self._json_error(400, str(e))
            return
        payload = {
            "tag": norm,
            "version": norm.lstrip("vV"),
            "release_type": rel_type,
            "size": size,
            "lan_apk_url": lan_apk_url,
            "lan_patch_url": lan_patch_url,
        }
        self.state.events.publish("app_update", payload)
        self._json_response({"ok": True, **payload})

    def _handle_tour_complete(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        cl = int(self.headers.get("Content-Length", "0") or 0)
        if cl > 0:
            self.rfile.read(cl)
        eff_ver = self.state.effective_version()
        eff_rt = self.state.effective_release_type()
        self.state.last_seen_version = eff_ver
        self.state.last_tour_major_version = updater.parse_version(eff_ver)[0]
        self.state.last_tour_tag = updater.normalize_tag(eff_ver)
        self.state.persist_config()
        auto_tour = updater.determine_tour_trigger(
            eff_ver,
            self.state.last_tour_major_version,
            eff_rt,
            self.state.last_tour_tag,
        )
        self._json_response({
            "ok": True,
            "last_seen_version": self.state.last_seen_version,
            "last_tour_major_version": self.state.last_tour_major_version,
            "last_tour_tag": self.state.last_tour_tag,
            "auto_tour": auto_tour,
        })

    def _publish_devices(self) -> dict:
        payload = {
            "require_pairing": self.state.require_pairing,
            "devices": self.state.devices.list_devices() if self.state.devices else [],
            "pending": self.state.devices.list_pending() if self.state.devices else [],
        }
        self.state.events.publish("devices_changed", payload)
        return payload

    def _handle_devices_get(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        self._json_response({
            "require_pairing": self.state.require_pairing,
            "devices": self.state.devices.list_devices() if self.state.devices else [],
            "pending": self.state.devices.list_pending() if self.state.devices else [],
        })

    def _handle_pair_request(self):
        body = self._read_json_body() or {}
        name = str(body.get("device_name", "Phone")).strip() or "Phone"
        if not self.state.devices:
            self._json_error(500, "Device store unavailable")
            return
        pend = self.state.devices.create_pending(name, self.client_address[0])
        self._publish_devices()
        if callable(self.state.on_notify):
            self.state.on_notify("Pairing Request", f"{pend['name']} ({pend['ip']}) — PIN: {pend['pin']}")
        self._json_response({"pending": True, "request_id": pend["request_id"], "name": pend["name"]})

    def _handle_pair_verify(self):
        body = self._read_json_body() or {}
        req_id = str(body.get("request_id", "")).strip()
        pin = str(body.get("pin", "")).strip()
        if not req_id or not pin or not self.state.devices:
            self._json_error(400, "Missing request_id or pin")
            return
        dev = self.state.devices.verify_pin(req_id, pin)
        if not dev:
            self._json_error(403, "Invalid or expired PIN")
            return
        self.state.persist_config()
        self._publish_devices()
        self._json_response({"paired": True, "device_id": dev["id"], "name": dev["name"], "token": dev["token"]})

    def _handle_pair_approve(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body() or {}
        req_id = str(body.get("request_id", "")).strip()
        if not req_id or not self.state.devices:
            self._json_error(400, "Missing request_id")
            return
        dev = self.state.devices.approve_pending(req_id)
        if not dev:
            self._json_error(404, "Pending request not found")
            return
        self.state.persist_config()
        payload = self._publish_devices()
        self._json_response({"approved": True, "device_id": dev["id"], **payload})

    def _handle_pair_status(self, req_id: str):
        if not req_id or not self.state.devices:
            self._json_error(400, "Missing request_id")
            return
        self._json_response(self.state.devices.poll_status(req_id))

    def _handle_history_resend(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body() or {}
        hid = str(body.get("id", "")).strip()
        item = self.state.history.get(hid) if (hid and self.state.history) else None
        if not item:
            self._json_error(404, "History item not found")
            return
        p = Path(item["path"])
        if not p.is_absolute():
            p = self._scope_root(item.get("scope", "receive")) / item["path"]
        if not p.is_file():
            self._json_error(404, "Original file no longer exists")
            return
        added = self.state.shares.add_paths([p])
        items = self.state.shares.list_items()
        if added:
            self.state.events.publish("inbox", {"items": items})
        self._json_response({"added": added, "items": items})

    def _handle_remote(self):
        body = self._read_json_body() or {}
        action = str(body.get("action", "")).strip()
        ok = win_native.execute_remote_action(action)
        if not ok:
            self._json_error(400, f"Unsupported action: {action}")
            return
        self._json_response({"ok": True, "action": action})

    def _handle_phone_notif_post(self):
        body = self._read_json_body() or {}
        app_name = str(body.get("app", "Phone"))
        title = str(body.get("title", ""))
        text = str(body.get("body", ""))
        if not title.strip() and not text.strip():
            self._json_error(400, "Empty notification")
            return
        if self.state.phone_notifs is None:
            self.state.phone_notifs = PhoneNotifStore()
        item = self.state.phone_notifs.add(app_name, title, text)
        if item["otp"] and self.state.auto_copy_otp:
            if win_native.clipboard_set_text(item["otp"]):
                self.state.last_clipboard_seq = win_native.get_clipboard_seq()
        if callable(self.state.on_notify):
            if item["otp"]:
                self.state.on_notify(f"OTP {item['otp']} ({item['app']})", item["body"][:120])
            else:
                self.state.on_notify(f"{item['app']}: {item['title']}", item["body"][:120])
        items = self.state.phone_notifs.list_items()
        self.state.events.publish("phone_notif", {"items": items})
        self._json_response({"item": item, "items": items})

    def _stream_file(self, target: Path | None, head_only: bool = False, inline: bool = False):
        if target is None or not target.is_file():
            if head_only:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._json_error(404, "File not found")
            return

        mime, _ = mimetypes.guess_type(str(target))
        mime = mime or "application/octet-stream"
        size = target.stat().st_size

        range_header = self.headers.get("Range")
        if size == 0:
            self.send_response(200)
            start, length = 0, 0
        elif range_header and range_header.startswith("bytes="):
            try:
                spec = range_header.split("=", 1)[1].split(",", 1)[0].strip()
                s_str, e_str = spec.split("-", 1)
                if s_str == "":
                    suffix = int(e_str)
                    start = max(0, size - suffix)
                    end = size - 1
                else:
                    start = int(s_str)
                    end = int(e_str) if e_str else size - 1
            except ValueError:
                if head_only:
                    self.send_response(416)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self._json_error(416, "Invalid Range")
                return
            if start >= size or start < 0 or end < start:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            end = min(end, size - 1)
            length = end - start + 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            start, length = 0, size
            self.send_response(200)

        utf8_name = urllib.parse.quote(target.name)
        ascii_name = target.name.encode("ascii", "ignore").decode("ascii").replace('"', "_") or "file"
        disp = "inline" if inline else "attachment"
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header(
            "Content-Disposition",
            f'{disp}; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}',
        )
        self.end_headers()

        if head_only or length == 0:
            return

        buf = bytearray(min(STREAM_BUF_SIZE, length))
        mv = memoryview(buf)
        wl_tok = f"dl:{threading.get_ident()}" if (self.state.wake_lock and size >= 16 * 1024 * 1024) else ""
        if wl_tok and self.state.wake_lock is not None:
            self.state.wake_lock.acquire(wl_tok)
        try:
            with open(target, "rb", buffering=SOCKET_BUF_SIZE) as f:
                f.seek(start)
                left = length
                while left > 0:
                    want = min(len(buf), left)
                    n = f.readinto(mv[:want])
                    if not n:
                        break
                    self.connection.sendall(mv[:n])
                    left -= n
        except (OSError, ConnectionError):
            self.close_connection = True
        finally:
            if wl_tok and self.state.wake_lock is not None:
                self.state.wake_lock.release(wl_tok)

    def _handle_sse(self):
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        sub = self.state.events.subscribe()
        try:
            self.wfile.write(b"event: ready\ndata: {}\n\n")
            self.wfile.flush()
            while True:
                try:
                    ev, payload = sub.get(timeout=20)
                    msg = f"event: {ev}\ndata: {json.dumps(payload)}\n\n".encode("utf-8")
                    self.wfile.write(msg)
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (OSError, ConnectionError):
            pass
        finally:
            self.state.events.unsubscribe(sub)

    def _handle_upload_init(self):
        body = self._read_json_body()
        if not body:
            self._json_error(400, "Invalid JSON body", close=True)
            return
        try:
            res = self.state.uploads.init_upload(
                rel_path=str(body.get("path", "")),
                filename=str(body.get("filename", "")),
                size=int(body.get("size", -1)),
                last_modified=int(body.get("last_modified", 0)),
                chunk_size=int(body.get("chunk_size", DEFAULT_CHUNK_SIZE)),
            )
        except (ValueError, OSError) as e:
            self._json_error(400, str(e))
            return
        if self.state.wake_lock is not None and res.get("upload_id"):
            self.state.wake_lock.acquire(f"ul:{res['upload_id']}")
        self._json_response(res)

    def _handle_upload_chunk(self, query: dict):
        try:
            upload_id = query.get("id", [""])[0]
            index = int(query.get("index", ["-1"])[0])
            offset = int(query.get("offset", ["-1"])[0])
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            self._json_error(400, "Invalid chunk headers", close=True)
            return
        if length < 0 or length > 64 * 1024 * 1024:
            self._json_error(413, "Chunk too large", close=True)
            return

        data_mv = self._read_exact_mv(length)
        if len(data_mv) != length:
            self._json_error(400, "Truncated chunk body", close=True)
            return
        try:
            res = self.state.uploads.write_chunk(upload_id, index, offset, data_mv)
        except (ValueError, OSError) as e:
            self._json_error(400, str(e))
            return
        self._json_response(res)

    def _handle_upload_complete(self):
        body = self._read_json_body()
        if not body or not body.get("upload_id"):
            self._json_error(400, "Missing upload_id", close=True)
            return
        uid = str(body["upload_id"])
        try:
            res = self.state.uploads.complete_upload(uid)
        except (ValueError, OSError) as e:
            self._json_error(400, str(e))
            return
        finally:
            if self.state.wake_lock is not None:
                self.state.wake_lock.release(f"ul:{uid}")
        self.state.events.publish("files_changed", {"saved": res["saved"]})
        rel_dir = res.get("rel_path") or ""
        rel_file = f"{rel_dir}/{res['saved']}" if rel_dir else res["saved"]
        if self.state.history:
            self.state.history.record("phone_to_pc", res["saved"], res.get("size", 0), 0.0, path=rel_file, scope="receive")
            self.state.events.publish("history", {"items": self.state.history.list_items()})
        if not self._is_local_client():
            if callable(self.state.on_notify):
                self.state.on_notify("File received from Phone", res["saved"])
            saved_path = (self.state.receive_dir / rel_dir / res["saved"]) if rel_dir else (self.state.receive_dir / res["saved"])
            if self.state.auto_open_received:
                threading.Thread(target=self.state.trigger_auto_open, args=(saved_path,), daemon=True).start()
        self._json_response(res)

    def _handle_legacy_upload(self, rel_path: str):
        target_dir = safe_resolve(self.state.receive_dir, rel_path)
        x_file_name = self.headers.get("X-File-Name", "")
        if target_dir is None or not target_dir.is_dir() or not x_file_name:
            self._json_error(400, "Invalid upload request", close=True)
            return
        filename = Path(urllib.parse.unquote(x_file_name)).name
        if not filename:
            self._json_error(400, "Invalid filename", close=True)
            return
        try:
            left = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json_error(400, "Invalid Content-Length", close=True)
            return

        dest = unique_dest_path(target_dir, filename)
        buf = bytearray(min(STREAM_BUF_SIZE, max(1, left)))
        mv = memoryview(buf)
        self.state.active_legacy_uploads += 1
        try:
            with open(dest, "wb", buffering=STREAM_BUF_SIZE) as f:
                while left > 0:
                    n = self.rfile.readinto(mv[: min(len(buf), left)])
                    if not n:
                        break
                    f.write(mv[:n])
                    left -= n
        except OSError as e:
            self._json_error(500, f"Gagal menyimpan file: {e}", close=True)
            return
        finally:
            self.state.active_legacy_uploads = max(0, self.state.active_legacy_uploads - 1)
        self.state.events.publish("files_changed", {"saved": dest.name})
        if self.state.history:
            try:
                sz = dest.stat().st_size
            except OSError:
                sz = 0
            self.state.history.record("phone_to_pc", dest.name, sz, 0.0, path=dest.name, scope="receive")
            self.state.events.publish("history", {"items": self.state.history.list_items()})
        if not self._is_local_client():
            if callable(self.state.on_notify):
                self.state.on_notify("File received from Phone", dest.name)
            if self.state.auto_open_received:
                threading.Thread(target=self.state.trigger_auto_open, args=(dest,), daemon=True).start()
        self._json_response({"saved": [dest.name], "count": 1})

    def _handle_pick_local(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        cl = int(self.headers.get("Content-Length", "0") or 0)
        if cl > 0:
            self.rfile.read(cl)
        paths = [Path(p) for p in pick_local_files_dialog(str(self.state.last_pick_dir))]
        if paths:
            self.state.last_pick_dir = paths[0].resolve().parent
            self.state.persist_config()
        added = self.state.shares.add_paths(paths, batch=_batch_label(paths))
        items = self.state.shares.list_items()
        if added:
            _record_sent_history(self.state, paths)
            self.state.events.publish("inbox", {"items": items})
        self._json_response({"added": added, "items": items})

    def _handle_share_local(self):
        if not self._is_authorized_local():
            self._json_error(403, "Forbidden", close=True)
            return
        body = self._read_json_body()
        if not body or not isinstance(body.get("paths"), list):
            self._json_error(400, "Expected {'paths': [...]}", close=True)
            return
        paths = [Path(str(p)) for p in body["paths"]]
        added = self.state.shares.add_paths(paths, batch=_batch_label(paths))
        items = self.state.shares.list_items()
        if added:
            _record_sent_history(self.state, paths)
            self.state.events.publish("inbox", {"items": items})
        self._json_response({"added": added, "items": items})

    def _json_response(self, data: dict, status: int = 200, close: bool = False):
        body = json.dumps(data).encode("utf-8")
        if close:
            self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if close:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _json_error(self, status: int, message: str, close: bool = False):
        self._json_response({"error": message}, status=status, close=close)


def _is_ui_only_patch(pm: patcher.PatchManager, prev_tag: str, target_tag: str) -> bool:
    if prev_tag and pm.only_ui_changed(prev_tag, target_tag):
        return True
    mf_files = pm.read_manifest(target_tag).get("files") or {}
    if not isinstance(mf_files, dict) or not mf_files:
        return False
    py_keys = [k for k in mf_files if str(k).endswith(".py")]
    if not py_keys:
        return True
    if not getattr(sys, "frozen", False):
        base_dir = Path(__file__).resolve().parent
        for k in py_keys:
            fp = base_dir / k
            if not fp.is_file():
                return False
            if hashlib.sha256(fp.read_bytes()).hexdigest().lower() != str(mf_files[k]).lower():
                return False
        return True
    return False


def build_updates_status(state: AppState) -> dict:
    vm = state.updater
    if vm is None:
        return {}
    st = vm.get_status(skipped_version=state.skipped_version)
    pm = state.patcher
    installed_patches = pm.list_installed_patches() if pm is not None else []
    installed_tags = {p["tag"] for p in installed_patches}
    staged_tag = pm.get_pending_tag() if pm is not None else ""
    state.staged_patch_tag = staged_tag
    eff_ver = state.effective_version()
    cur_v = updater.parse_version(eff_ver)

    st["current_version"] = eff_ver
    st["current_tag"] = updater.normalize_tag(eff_ver)
    st["shell_major"] = SHELL_MAJOR
    st["active_patch_tag"] = state.active_patch_tag
    st["staged_patch_tag"] = staged_tag
    st["cached_patches"] = [p["tag"] for p in installed_patches]

    seen_tags = set()
    for rel in st.get("releases", []):
        tag = rel["tag"]
        seen_tags.add(tag)
        has_patch = bool(rel.get("pc_patch") and rel["pc_patch"].get("url"))
        cached_patch = tag in installed_tags
        broken_patch = pm.is_broken(tag) if pm is not None else False
        same_major = updater.parse_version(tag)[0] == SHELL_MAJOR
        rel["has_patch"] = has_patch
        rel["cached_patch"] = cached_patch
        rel["broken_patch"] = broken_patch
        rel["can_hot_patch"] = bool(
            rel.get("release_type") == "small"
            and same_major
            and (has_patch or cached_patch)
            and not broken_patch
        )
        rv = updater.parse_version(tag)
        rel["relation"] = "current" if rv == cur_v else ("newer" if rv > cur_v else "older")

    for p in installed_patches:
        if p["tag"] in seen_tags:
            continue
        rv = updater.parse_version(p["tag"])
        st["releases"].append({
            "tag": p["tag"],
            "version": p["version"],
            "release_type": p.get("release_type", "small"),
            "urgent": False,
            "published_at": "",
            "notes": "Offline cached hot-patch",
            "exe": None,
            "apk": None,
            "pc_patch": None,
            "android_patch": None,
            "cached_exe": False,
            "cached_apk": False,
            "has_patch": False,
            "cached_patch": True,
            "broken_patch": False,
            "can_hot_patch": True,
            "relation": "current" if rv == cur_v else ("newer" if rv > cur_v else "older"),
        })
    st["releases"].sort(key=lambda r: updater.parse_version(r["tag"]), reverse=True)
    return st


def run_background_stage(state: AppState) -> str:
    """Silent background check + atomic staging of newer Small Updates into pending_patch.json."""
    vm = state.updater
    pm = state.patcher
    if vm is None:
        return ""
    rels = vm.fetch_releases(timeout=6.0, silent=True)
    staged = ""
    if pm is not None and rels:
        cur_v = updater.parse_version(state.effective_version())
        skip_tag = updater.normalize_tag(state.skipped_version) if state.skipped_version else ""
        for rel in rels:
            tag = rel["tag"]
            if updater.parse_version(tag) <= cur_v:
                break
            if tag == skip_tag or tag == state.active_patch_tag or tag == pm.get_pending_tag():
                continue
            if rel.get("release_type") != "small":
                continue
            if updater.parse_version(tag)[0] != SHELL_MAJOR:
                continue
            pc_patch = rel.get("pc_patch")
            if not pc_patch or not pc_patch.get("url") or pm.is_broken(tag):
                continue
            try:
                zip_path = vm.download_asset(tag, kind="pc_patch")
                pm.stage_patch_bytes(tag, zip_path.read_bytes(), expected_sha256=pc_patch.get("sha256", ""))
                staged = pm.get_pending_tag()
                state.staged_patch_tag = staged
            except Exception:
                pass
            break
    state.events.publish("update_status", build_updates_status(state))
    return staged


def load_ui_html() -> str:
    patch_dir = os.environ.get("WIRELESSUP_PATCH_DIR", "").strip()
    if patch_dir:
        patched_ui = Path(patch_dir) / "ui.html"
        if patched_ui.is_file():
            return patched_ui.read_text(encoding="utf-8")
    for candidate in (RESOURCE_DIR / "ui.html", Path(__file__).resolve().parent / "ui.html"):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    return "<!DOCTYPE html><html><body><h1>WirelessUP ui.html missing</h1></body></html>"


def create_server(
    root_dir: Path | None = None,
    share_dir: Path | None = None,
    config_path: Path | None = None,
    port: int = 8080,
    local_token: str | None = None,
    ui_html_override: str | None = None,
    initial_shares: list[Path] | None = None,
    patch_manager: patcher.PatchManager | None = None,
) -> tuple[FastThreadingHTTPServer, AppState]:
    cfg_file = config_path or DEFAULT_CONFIG_FILE
    default_dir = (root_dir if root_dir is not None else APP_DIR / "From HP").resolve()
    default_dir.mkdir(parents=True, exist_ok=True)
    cfg = load_config(cfg_file, default_dir)

    recv = root_dir.resolve() if root_dir is not None else Path(cfg["receive_dir"]).resolve()
    recv.mkdir(parents=True, exist_ok=True)
    if share_dir is not None:
        shr = share_dir.resolve()
        shr.mkdir(parents=True, exist_ok=True)
    elif root_dir is not None:
        shr = recv
    else:
        shr = Path(cfg["share_dir"]).resolve()
        shr.mkdir(parents=True, exist_ok=True)

    last_pick = Path(cfg["last_pick_dir"]).resolve()
    if not last_pick.is_dir():
        last_pick = shr

    shares = ShareRegistry()
    if initial_shares:
        shares.add_paths(initial_shares)

    pm = patch_manager if patch_manager is not None else patcher.PatchManager(shell_major=SHELL_MAJOR)
    env_active_tag = updater.normalize_tag(os.environ.get("WIRELESSUP_ACTIVE_PATCH_TAG", ""))
    active_tag = env_active_tag or pm.get_active_state().get("active_tag", "")
    if active_tag and not (pm.patches_dir / active_tag / "manifest.json").is_file():
        active_tag = ""
    staged_tag = pm.get_pending_tag()

    state = AppState(
        receive_dir=recv,
        share_dir=shr,
        last_pick_dir=last_pick,
        config_path=cfg_file,
        port=port,
        ips=get_lan_ips(),
        local_token=local_token or secrets.token_hex(16),
        shares=shares,
        events=EventHub(),
        uploads=ChunkedUploadManager(recv),
        clipboard=ClipboardStore(),
        shelf=ShelfQueue(),
        auto_copy_clipboard=bool(cfg.get("auto_copy_clipboard", True)),
        auto_push_clipboard=bool(cfg.get("auto_push_clipboard", True)),
        auto_open_received=bool(cfg.get("auto_open_received", True)),
        open_app_mode=str(cfg.get("open_app_mode", "explorer")),
        open_app_path=str(cfg.get("open_app_path", "")),
        skipped_version=str(cfg.get("skipped_version", "")),
        last_seen_version=str(cfg.get("last_seen_version", "")),
        last_tour_major_version=int(cfg.get("last_tour_major_version", 0) or 0),
        last_tour_tag=str(cfg.get("last_tour_tag", "")),
        require_pairing=bool(cfg.get("require_pairing", True)),
        usb_tunnel_enabled=bool(cfg.get("usb_tunnel_enabled", True)),
        auto_open_url=bool(cfg.get("auto_open_url", False)),
        auto_copy_otp=bool(cfg.get("auto_copy_otp", True)),
        usb_serials=[],
        devices=TrustedDeviceStore(cfg.get("trusted_devices")),
        history=TransferHistory(max_items=20),
        phone_notifs=PhoneNotifStore(max_items=15),
        drag_enabled=bool(cfg.get("drag_enabled", True)),
        lang=str(cfg.get("lang", "en")),
        patcher=pm,
        active_patch_tag=active_tag,
        staged_patch_tag=staged_tag,
        updater=None,
        wake_lock=win_native.WakeLockController(),
        ui_html=ui_html_override if ui_html_override is not None else load_ui_html(),
    )
    state.updater = updater.VersionManager(state.effective_version())
    handler = partial(WirelessUPHandler, state=state)

    bind_port = port
    server = None
    while bind_port < 65535:
        try:
            server = FastThreadingHTTPServer(("0.0.0.0", bind_port), handler)
            break
        except OSError as e:
            if bind_port != 0 and e.errno in (98, 10048):
                bind_port += 1
            else:
                raise
    if server is None:
        raise RuntimeError("No free port available")
    state.port = server.server_address[1]
    return server, state


def write_state_file(state_file: Path, port: int, token: str) -> None:
    payload = {"port": port, "token": token, "pid": os.getpid()}
    state_file.write_text(json.dumps(payload), encoding="utf-8")


def find_running_server_port(state_file: Path = DEFAULT_STATE_FILE) -> int | None:
    if not state_file.is_file():
        return None
    try:
        info = json.loads(state_file.read_text(encoding="utf-8"))
        port = int(info["port"])
    except (OSError, KeyError, ValueError, json.JSONDecodeError):
        return None
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=0.6)
    try:
        conn.request("GET", "/api/health")
        resp = conn.getresponse()
        resp.read()
        return port if resp.status == 200 else None
    except OSError:
        return None
    finally:
        conn.close()


def try_handoff_to_running_server(
    paths: list[Path],
    state_file: Path = DEFAULT_STATE_FILE,
) -> bool:
    if not state_file.is_file():
        return False
    try:
        info = json.loads(state_file.read_text(encoding="utf-8"))
        port = int(info["port"])
        token = str(info["token"])
    except (OSError, KeyError, ValueError, json.JSONDecodeError):
        return False

    body = json.dumps({"paths": [str(Path(p).resolve()) for p in paths]}).encode("utf-8")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        conn.request(
            "POST",
            "/api/share-local",
            body=body,
            headers={
                "Content-Type": "application/json",
                "X-Local-Token": token,
            },
        )
        resp = conn.getresponse()
        resp.read()
        return resp.status == 200
    except OSError:
        return False
    finally:
        conn.close()


def install_windows_sendto(target_path: Path) -> Path:
    sendto_dir = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "SendTo"
    sendto_dir.mkdir(parents=True, exist_ok=True)
    lnk_path = sendto_dir / "WirelessUP.lnk"
    target = str(target_path.resolve()).replace("'", "''")
    lnk = str(lnk_path.resolve()).replace("'", "''")
    workdir = str(target_path.resolve().parent).replace("'", "''")
    ps = (
        f"$s=(New-Object -COM WScript.Shell).CreateShortcut('{lnk}');"
        f"$s.TargetPath='{target}';$s.WorkingDirectory='{workdir}';$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    return lnk_path


def _print_connect_info(state: AppState) -> None:
    primary_url = f"http://{state.ips[0]}:{state.port}"
    print(f"\nWirelessUP v{VERSION}  {WATERMARK}")
    print("-" * 46)
    print(f"Masuk (HP -> Laptop)  : {state.receive_dir}")
    print(f"Bagikan (Laptop -> HP): {state.share_dir}")
    print("")
    try:
        print(qr_svg.to_terminal(primary_url))
    except ValueError:
        pass
    print("")
    for ip in state.ips:
        print(f"  http://{ip}:{state.port}")
    print("-" * 46)
    sys.stdout.flush()


def _run_tray_mode(server: FastThreadingHTTPServer, state: AppState) -> None:
    import drop_ring
    import tray_win

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True, name="WirelessUP-HTTP")
    srv_thread.start()

    ring_app = drop_ring.DropRingApp(
        on_drop_action=lambda act, paths: execute_drop_action(state, act, paths),
        is_enabled=lambda: state.drag_enabled,
    )

    def _autostart_cmd() -> str:
        if getattr(sys, "frozen", False):
            return f'"{Path(sys.executable).resolve()}" --tray --silent'
        vbs = APP_DIR / "Start-WirelessUP-Tray.vbs"
        return f'wscript.exe "{vbs.resolve()}"'

    def _toggle_drag():
        state.drag_enabled = not state.drag_enabled
        state.persist_config()
        ring_app.show_toast("Ctrl+Drag aktif" if state.drag_enabled else "Ctrl+Drag dijeda")

    def _push_clip():
        res = push_laptop_clipboard(state)
        if res["kind"] == "image":
            ring_app.show_toast("Screenshot dikirim ke HP")
        elif res["kind"] == "text":
            ring_app.show_toast("Clipboard dikirim ke HP")
        else:
            ring_app.show_toast("Clipboard kosong")

    def _toggle_auto_clip():
        state.auto_push_clipboard = not state.auto_push_clipboard
        state.persist_config()
        state.events.publish("config_changed", {"auto_push_clipboard": state.auto_push_clipboard})
        ring_app.show_toast("Auto-Sync Clipboard ON" if state.auto_push_clipboard else "Auto-Sync Clipboard OFF")

    def _toggle_auto_open():
        state.auto_open_received = not state.auto_open_received
        state.persist_config()
        state.events.publish("config_changed", {"auto_open_received": state.auto_open_received})
        ring_app.show_toast("Auto-Open Files ON" if state.auto_open_received else "Auto-Open Files OFF")

    def _quit():
        server.shutdown()
        server.server_close()
        ring_app.request_quit()

    state.on_request_exit = _quit

    def _update_label() -> str:
        if state.updater is None:
            return ""
        st = state.updater.get_status(skipped_version=state.skipped_version)
        return f"Update Available ({st['latest_tag']})" if st.get("update_available") else ""

    tray = tray_win.TrayIcon(
        tooltip=f"WirelessUP — http://{state.ips[0]}:{state.port}",
        on_open_ui=lambda: webbrowser.open(f"http://127.0.0.1:{state.port}"),
        on_push_clipboard=_push_clip,
        on_open_receive_dir=lambda: win_native.open_in_explorer(state.receive_dir),
        get_drag_enabled=lambda: state.drag_enabled,
        on_toggle_drag=_toggle_drag,
        get_autostart=win_native.get_autostart,
        on_toggle_autostart=lambda: win_native.set_autostart(not win_native.get_autostart(), _autostart_cmd()),
        on_quit=_quit,
        get_auto_push_clip=lambda: state.auto_push_clipboard,
        on_toggle_auto_push_clip=_toggle_auto_clip,
        get_auto_open=lambda: state.auto_open_received,
        on_toggle_auto_open=_toggle_auto_open,
        get_update_label=_update_label,
    )
    state.on_notify = tray.notify
    tray.start()
    try:
        ring_app.run()
    finally:
        tray.stop()
        server.shutdown()
        server.server_close()


def start_server():
    ensure_stdio_streams()
    if len(sys.argv) >= 2 and sys.argv[1] in ("--_pick-files", "--_pick-dir", "--_pick-exe"):
        init_dir = sys.argv[2] if len(sys.argv) >= 3 else ""
        sys.exit(_run_picker_helper(sys.argv[1], init_dir))

    parser = argparse.ArgumentParser(description=f"WirelessUP {WATERMARK}")
    parser.add_argument("-p", "--port", type=int, default=8080)
    parser.add_argument("-d", "--dir", type=str, default=None, help="Override incoming folder (HP -> Laptop)")
    parser.add_argument("--share-dir", type=str, default=None, help="Override shared folder (Laptop -> HP)")
    parser.add_argument("--send", nargs="+", metavar="FILE", help="Share file(s) to phone")
    parser.add_argument("--install-sendto", action="store_true", help="Add WirelessUP to Windows Send-To menu")
    parser.add_argument("--tray", action="store_true", help="Run silently in Windows System Tray with Ctrl+Drag Drop Ring")
    parser.add_argument("--silent", action="store_true", help="Do not auto-open browser on startup")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    if args.install_sendto:
        target = Path(sys.executable) if getattr(sys, "frozen", False) else APP_DIR / "Send-To-HP.bat"
        lnk = install_windows_sendto(target)
        print(f"Terpasang di menu Send To: {lnk}")
        return

    send_paths = [Path(p) for p in (args.send or [])]
    if send_paths and try_handoff_to_running_server(send_paths):
        print(f"{len(send_paths)} file ditambahkan ke sesi aktif.")
        return

    if not send_paths:
        existing_port = find_running_server_port(DEFAULT_STATE_FILE)
        if existing_port is not None:
            if not args.silent and not args.no_browser:
                webbrowser.open(f"http://127.0.0.1:{existing_port}")
            return

    server, state = create_server(
        root_dir=Path(args.dir) if args.dir else None,
        share_dir=Path(args.share_dir) if args.share_dir else None,
        port=args.port,
        initial_shares=send_paths,
    )
    if state.patcher is not None and state.active_patch_tag:
        state.patcher.confirm_boot_healthy(state.active_patch_tag)
    write_state_file(DEFAULT_STATE_FILE, state.port, state.local_token)

    def _disc_payload() -> dict:
        ips = get_lan_ips()
        state.ips = ips
        return {
            "app": "WirelessUP",
            "name": socket.gethostname(),
            "ip": ips[0],
            "ips": ips,
            "port": state.port,
            "version": VERSION,
        }

    disc = discovery.DiscoveryResponder(_disc_payload)
    disc.start()
    clip_mon = LaptopClipboardMonitor(state)
    clip_mon.start()

    def _on_usb_change(serials: list[str]) -> None:
        state.usb_serials = serials
        state.events.publish("config_changed", {"usb_serials": serials})

    usb_mon = usb_bridge.UsbTunnelMonitor(
        port=state.port,
        is_enabled=lambda: state.usb_tunnel_enabled,
        app_dir=APP_DIR,
        on_change=_on_usb_change,
    )
    usb_mon.start()

    if state.updater is not None:
        state.updater.cache_current_exe()

        def _silent_update_stage() -> None:
            try:
                run_background_stage(state)
            except Exception:
                pass

        # Zero-wait startup: defer background update check & silent staging by 2.5s
        threading.Timer(2.5, _silent_update_stage).start()

    use_tray = args.tray or getattr(sys, "frozen", False)
    try:
        if use_tray:
            if not args.silent and not args.no_browser:
                threading.Timer(0.5, lambda: webbrowser.open(f"http://127.0.0.1:{state.port}")).start()
            _run_tray_mode(server, state)
        else:
            _print_connect_info(state)
            if not args.silent and not args.no_browser:
                threading.Timer(0.4, lambda: webbrowser.open(f"http://127.0.0.1:{state.port}")).start()
            server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        server.shutdown()
        server.server_close()
    finally:
        state.uploads.close_all()
        if state.wake_lock is not None:
            state.wake_lock.stop()
        usb_mon.stop()
        clip_mon.stop()
        disc.stop()
        DEFAULT_STATE_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    start_server()
