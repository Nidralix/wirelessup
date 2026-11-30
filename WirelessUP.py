#!/usr/bin/env python3
"""WirelessUP — Portable LAN file transfer. -Lana Auburnwood"""

from __future__ import annotations

import argparse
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
import urllib.parse
import webbrowser
from dataclasses import dataclass
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import qr_svg
from transfer import (
    DEFAULT_CHUNK_SIZE,
    STREAM_BUF_SIZE,
    TMP_DIR_NAME,
    ChunkedUploadManager,
    EventHub,
    ShareRegistry,
    is_dir_writable,
    load_config,
    safe_resolve,
    save_config,
    unique_dest_path,
)

for _stream in (sys.stdout, sys.stderr):
    if _stream and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

VERSION = "2.1.0"
WATERMARK = "-Lana Auburnwood"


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
    ui_html: str

    def persist_config(self) -> None:
        save_config(self.config_path, {
            "receive_dir": str(self.receive_dir),
            "share_dir": str(self.share_dir),
            "last_pick_dir": str(self.last_pick_dir),
        })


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
        result = list(filedialog.askopenfilenames(title="Pilih file untuk dikirim ke HP", initialdir=init))
        print(json.dumps(result))
    else:
        chosen = filedialog.askdirectory(title="Pilih folder", initialdir=init)
        print(json.dumps(chosen or ""))
    root.destroy()
    return 0


def pick_local_files_dialog(initial_dir: str = "") -> list[str]:
    """Run native OS file picker in an isolated child process (works in .py and frozen .exe)."""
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
    """Run native OS folder picker in an isolated child process (works in .py and frozen .exe)."""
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


class FastThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def get_request(self):
        conn, addr = super().get_request()
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        for opt in (socket.SO_RCVBUF, socket.SO_SNDBUF):
            try:
                conn.setsockopt(socket.SOL_SOCKET, opt, STREAM_BUF_SIZE)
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
        sys.stderr.write(f"[{self.client_address[0]}] {msg}\n")

    def _is_local_client(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _is_authorized_local(self) -> bool:
        if not self._is_local_client():
            return False
        token = self.headers.get("X-Local-Token", "")
        return secrets.compare_digest(token, self.state.local_token)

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

    def _read_exact(self, length: int) -> bytes:
        buf = bytearray(length)
        mv = memoryview(buf)
        got = 0
        while got < length:
            n = self.rfile.readinto(mv[got:])
            if not n:
                break
            got += n
        return bytes(mv[:got])

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/api/download":
            scope = query.get("scope", ["receive"])[0]
            target = safe_resolve(self._scope_root(scope), query.get("path", [""])[0])
            self._stream_file(target, head_only=True)
        elif parsed.path.startswith("/api/shared/"):
            token = urllib.parse.unquote(parsed.path[len("/api/shared/") :])
            self._stream_file(self.state.shares.get_path(token), head_only=True)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/health":
            self._json_response({"ok": True, "version": VERSION})
        elif parsed.path == "/api/info":
            self._handle_info()
        elif parsed.path == "/api/list":
            scope = query.get("scope", ["receive"])[0]
            self._handle_list(query.get("path", [""])[0], scope=scope)
        elif parsed.path == "/api/inbox":
            self._json_response({"items": self.state.shares.list_items()})
        elif parsed.path == "/api/download":
            scope = query.get("scope", ["receive"])[0]
            target = safe_resolve(self._scope_root(scope), query.get("path", [""])[0])
            self._stream_file(target, head_only=False)
        elif parsed.path.startswith("/api/shared/"):
            token = urllib.parse.unquote(parsed.path[len("/api/shared/") :])
            self._stream_file(self.state.shares.get_path(token), head_only=False)
        elif parsed.path == "/api/events":
            self._handle_sse()
        else:
            self._serve_ui()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/upload/init":
            self._handle_upload_init()
        elif parsed.path == "/api/upload/complete":
            self._handle_upload_complete()
        elif parsed.path == "/api/upload":
            self._handle_legacy_upload(query.get("path", [""])[0])
        elif parsed.path == "/api/pick-local":
            self._handle_pick_local()
        elif parsed.path == "/api/share-local":
            self._handle_share_local()
        elif parsed.path == "/api/pick-dir":
            self._handle_pick_dir()
        elif parsed.path == "/api/set-dir":
            self._handle_set_dir()
        else:
            self._json_error(404, "Not found", close=True)

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/upload/chunk":
            self._handle_upload_chunk(urllib.parse.parse_qs(parsed.query))
        else:
            self._json_error(404, "Not found", close=True)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/inbox":
            if not self._is_authorized_local():
                self._json_error(403, "Forbidden", close=True)
                return
            query = urllib.parse.parse_qs(parsed.query)
            token = query.get("id", [""])[0]
            if token:
                self.state.shares.remove(token)
            else:
                self.state.shares.clear()
            items = self.state.shares.list_items()
            self.state.events.publish("inbox", {"items": items})
            self._json_response({"items": items})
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
        self._json_response({
            "version": VERSION,
            "watermark": WATERMARK,
            "receive_dir": str(self.state.receive_dir),
            "share_dir": str(self.state.share_dir),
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

    def _stream_file(self, target: Path | None, head_only: bool = False):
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
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header(
            "Content-Disposition",
            f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}",
        )
        self.end_headers()

        if head_only or length == 0:
            return

        buf = bytearray(min(STREAM_BUF_SIZE, length))
        mv = memoryview(buf)
        try:
            with open(target, "rb", buffering=0) as f:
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

        data = self._read_exact(length)
        if len(data) != length:
            self._json_error(400, "Truncated chunk body", close=True)
            return
        try:
            res = self.state.uploads.write_chunk(upload_id, index, offset, data)
        except (ValueError, OSError) as e:
            self._json_error(400, str(e))
            return
        self._json_response(res)

    def _handle_upload_complete(self):
        body = self._read_json_body()
        if not body or not body.get("upload_id"):
            self._json_error(400, "Missing upload_id", close=True)
            return
        try:
            res = self.state.uploads.complete_upload(str(body["upload_id"]))
        except (ValueError, OSError) as e:
            self._json_error(400, str(e))
            return
        self.state.events.publish("files_changed", {"saved": res["saved"]})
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
        self.state.events.publish("files_changed", {"saved": dest.name})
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
        added = self.state.shares.add_paths(paths)
        items = self.state.shares.list_items()
        if added:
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
        added = self.state.shares.add_paths(paths)
        items = self.state.shares.list_items()
        if added:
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


def load_ui_html() -> str:
    ui_path = RESOURCE_DIR / "ui.html"
    if ui_path.is_file():
        return ui_path.read_text(encoding="utf-8")
    return "<!DOCTYPE html><html><body><h1>WirelessUP ui.html missing</h1></body></html>"


def create_server(
    root_dir: Path | None = None,
    share_dir: Path | None = None,
    config_path: Path | None = None,
    port: int = 8080,
    local_token: str | None = None,
    ui_html_override: str | None = None,
    initial_shares: list[Path] | None = None,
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
        ui_html=ui_html_override if ui_html_override is not None else load_ui_html(),
    )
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


def start_server():
    if len(sys.argv) >= 2 and sys.argv[1] in ("--_pick-files", "--_pick-dir"):
        init_dir = sys.argv[2] if len(sys.argv) >= 3 else ""
        sys.exit(_run_picker_helper(sys.argv[1], init_dir))

    parser = argparse.ArgumentParser(description=f"WirelessUP {WATERMARK}")
    parser.add_argument("-p", "--port", type=int, default=8080)
    parser.add_argument("-d", "--dir", type=str, default=None, help="Override incoming folder (HP -> Laptop)")
    parser.add_argument("--share-dir", type=str, default=None, help="Override shared folder (Laptop -> HP)")
    parser.add_argument("--send", nargs="+", metavar="FILE", help="Share file(s) to phone")
    parser.add_argument("--install-sendto", action="store_true", help="Add WirelessUP to Windows Send-To menu")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("files", nargs="*", metavar="FILE", help="Optional file(s) dropped onto executable")
    args = parser.parse_args()

    if args.install_sendto:
        target = Path(sys.executable) if getattr(sys, "frozen", False) else APP_DIR / "Send-To-HP.bat"
        lnk = install_windows_sendto(target)
        print(f"Terpasang di menu Send To: {lnk}")
        return

    send_paths = [Path(p) for p in (*(args.send or []), *(args.files or []))]
    if send_paths and try_handoff_to_running_server(send_paths):
        print(f"{len(send_paths)} file ditambahkan ke sesi aktif.")
        return

    server, state = create_server(
        root_dir=Path(args.dir) if args.dir else None,
        share_dir=Path(args.share_dir) if args.share_dir else None,
        port=args.port,
        initial_shares=send_paths,
    )
    write_state_file(DEFAULT_STATE_FILE, state.port, state.local_token)
    _print_connect_info(state)

    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(f"http://127.0.0.1:{state.port}")).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBerhenti.")
        server.shutdown()
        server.server_close()
    finally:
        DEFAULT_STATE_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    start_server()
