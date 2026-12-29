"""Core transfer primitives: zero-copy shares, SSE pub/sub, resumable parallel uploads."""

from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import re
import secrets
import sys
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path

try:
    import win_native
except Exception:
    win_native = None

STREAM_BUF_SIZE = 1024 * 1024          # 1 MB overlapped disk/socket streaming chunk (L3-cache sweet spot)
SOCKET_BUF_SIZE = 2 * 1024 * 1024      # 2 MB TCP socket buffer
DEFAULT_CHUNK_SIZE = 8 * 1024 * 1024   # 8 MB per parallel upload chunk
WRITER_QUEUE_MAX = 4                   # bounded backpressure (~32 MB max RAM per upload session)
TMP_DIR_NAME = ".wirelessup_tmp"


def _set_ntfs_sparse(fh, enable: bool = True) -> bool:
    """Delegate NTFS sparse toggle to 64-bit-safe win_native helper."""
    if win_native is not None and hasattr(win_native, "set_ntfs_sparse"):
        return bool(win_native.set_ntfs_sparse(fh, enable))
    return False


def _map_write_error(err: OSError) -> OSError:
    winerr = getattr(err, "winerror", None)
    if winerr in (39, 112) or err.errno == 28:
        return OSError(err.errno or 28, "Disk full — free space and retry")
    if winerr == 223:
        return OSError(err.errno or 27, "FAT32 drive max file size is 4 GB — choose an NTFS/exFAT folder")
    return err


def safe_resolve(root_dir: Path, rel_path: str) -> Path | None:
    """Resolve URL relative path within root_dir, blocking path traversal."""
    root = root_dir.resolve()
    decoded = urllib.parse.unquote(rel_path).lstrip("/\\")
    target = (root / decoded).resolve()
    if not target.is_relative_to(root):
        return None
    return target


def unique_dest_path(target_dir: Path, filename: str) -> Path:
    dest = target_dir / filename
    counter = 1
    stem, suffix = dest.stem, dest.suffix
    while dest.exists():
        dest = target_dir / f"{stem}_{counter}{suffix}"
        counter += 1
    return dest


def is_dir_writable(path: Path) -> bool:
    """Verify directory exists and accepts file creation without leaving artifacts."""
    if not path.is_dir():
        return False
    probe = path / f".wirelessup_probe_{secrets.token_hex(4)}"
    try:
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def load_config(config_path: Path, default_dir: Path) -> dict:
    """Load portable config; fall back to default_dir if paths do not exist on this PC."""
    fallback = str(default_dir.resolve())
    raw: dict = {}
    if config_path.is_file():
        try:
            parsed = json.loads(config_path.read_text(encoding="utf-8-sig"))
            if isinstance(parsed, dict):
                raw = parsed
        except (OSError, json.JSONDecodeError):
            raw = {}

    def valid_dir(key: str) -> str:
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            p = Path(val)
            if p.is_dir():
                return str(p.resolve())
        return fallback

    lang = str(raw.get("lang", "en")).lower()
    if lang not in ("en", "zh", "ko", "id"):
        lang = "en"
    open_mode = str(raw.get("open_app_mode", "explorer")).lower()
    if open_mode not in ("explorer", "default_app", "custom"):
        open_mode = "explorer"

    raw_devs = raw.get("trusted_devices")
    trusted_devices = [d for d in raw_devs if isinstance(d, dict) and d.get("id") and d.get("token")] if isinstance(raw_devs, list) else []
    try:
        last_tour_major = max(0, int(raw.get("last_tour_major_version", 0) or 0))
    except (TypeError, ValueError):
        last_tour_major = 0

    return {
        "receive_dir": valid_dir("receive_dir"),
        "share_dir": valid_dir("share_dir"),
        "last_pick_dir": valid_dir("last_pick_dir"),
        "auto_copy_clipboard": bool(raw.get("auto_copy_clipboard", True)),
        "auto_push_clipboard": bool(raw.get("auto_push_clipboard", True)),
        "auto_open_received": bool(raw.get("auto_open_received", True)),
        "open_app_mode": open_mode,
        "open_app_path": str(raw.get("open_app_path", "")).strip(),
        "skipped_version": str(raw.get("skipped_version", "")).strip(),
        "last_seen_version": str(raw.get("last_seen_version", "")).strip(),
        "last_tour_major_version": last_tour_major,
        "last_tour_tag": str(raw.get("last_tour_tag", "")).strip(),
        "require_pairing": bool(raw.get("require_pairing", True)),
        "trusted_devices": trusted_devices,
        "usb_tunnel_enabled": bool(raw.get("usb_tunnel_enabled", True)),
        "auto_open_url": bool(raw.get("auto_open_url", False)),
        "auto_copy_otp": bool(raw.get("auto_copy_otp", True)),
        "drag_enabled": bool(raw.get("drag_enabled", True)),
        "lang": lang,
    }


def save_config(config_path: Path, data: dict) -> None:
    lang = str(data.get("lang", "en")).lower()
    if lang not in ("en", "zh", "ko", "id"):
        lang = "en"
    open_mode = str(data.get("open_app_mode", "explorer")).lower()
    if open_mode not in ("explorer", "default_app", "custom"):
        open_mode = "explorer"
    raw_devs = data.get("trusted_devices")
    trusted_devices = [d for d in raw_devs if isinstance(d, dict) and d.get("id") and d.get("token")] if isinstance(raw_devs, list) else []
    try:
        last_tour_major = max(0, int(data.get("last_tour_major_version", 0) or 0))
    except (TypeError, ValueError):
        last_tour_major = 0
    payload = {
        "receive_dir": str(data.get("receive_dir", "")),
        "share_dir": str(data.get("share_dir", "")),
        "last_pick_dir": str(data.get("last_pick_dir", "")),
        "auto_copy_clipboard": bool(data.get("auto_copy_clipboard", True)),
        "auto_push_clipboard": bool(data.get("auto_push_clipboard", True)),
        "auto_open_received": bool(data.get("auto_open_received", True)),
        "open_app_mode": open_mode,
        "open_app_path": str(data.get("open_app_path", "")).strip(),
        "skipped_version": str(data.get("skipped_version", "")).strip(),
        "last_seen_version": str(data.get("last_seen_version", "")).strip(),
        "last_tour_major_version": last_tour_major,
        "last_tour_tag": str(data.get("last_tour_tag", "")).strip(),
        "require_pairing": bool(data.get("require_pairing", True)),
        "trusted_devices": trusted_devices,
        "usb_tunnel_enabled": bool(data.get("usb_tunnel_enabled", True)),
        "auto_open_url": bool(data.get("auto_open_url", False)),
        "auto_copy_otp": bool(data.get("auto_copy_otp", True)),
        "drag_enabled": bool(data.get("drag_enabled", True)),
        "lang": lang,
    }
    try:
        config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError:
        pass


class EventHub:
    """Thread-safe Server-Sent Events pub/sub hub."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: set[queue.Queue] = set()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=64)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subs.discard(q)

    def publish(self, event: str, data: dict) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait((event, data))
            except queue.Full:
                pass


class ShareRegistry:
    """Zero-copy Laptop -> Phone shared file registry keyed by opaque session tokens."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, Path] = {}
        self._batches: dict[str, str] = {}

    def add_paths(self, paths: list[Path], batch: str = "") -> list[dict]:
        added = []
        clean_batch = "".join(c for c in str(batch) if c.isalnum() or c in ("_", "-"))[:32]
        with self._lock:
            for raw_path in paths:
                p = Path(raw_path).resolve()
                if not p.is_file():
                    continue
                existing = next((t for t, ep in self._items.items() if ep == p), None)
                token = existing or secrets.token_urlsafe(8)
                self._items[token] = p
                self._batches[token] = clean_batch
                added.append(self._serialize(token, p, clean_batch))
        return added

    def list_items(self) -> list[dict]:
        with self._lock:
            stale = [t for t, p in self._items.items() if not p.is_file()]
            for t in stale:
                self._items.pop(t, None)
                self._batches.pop(t, None)
            return [self._serialize(t, p, self._batches.get(t, "")) for t, p in self._items.items()]

    def get_path(self, token: str) -> Path | None:
        with self._lock:
            p = self._items.get(token)
        return p if (p and p.is_file()) else None

    def remove(self, token: str) -> bool:
        with self._lock:
            self._batches.pop(token, None)
            return self._items.pop(token, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._batches.clear()

    @staticmethod
    def _serialize(token: str, path: Path, batch: str = "") -> dict:
        return {
            "id": token,
            "name": path.name,
            "size": path.stat().st_size,
            "url": f"/api/shared/{urllib.parse.quote(token)}",
            "batch": batch,
        }


class ChunkedUploadManager:
    """Resumable, out-of-order parallel chunked upload manager.

    Stores in-flight `.part` and `.part.json` files inside `root_dir/.wirelessup_tmp`
    and uses a per-upload dedicated async disk writer thread with bounded backpressure
    so network ingestion and disk writes overlap cleanly. Final completion is an instant
    O(1) same-drive `os.replace()` even for 10+ GB files.
    """

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.tmp_dir = self.root_dir / TMP_DIR_NAME
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._sessions: dict[str, dict] = {}

    @staticmethod
    def _new_session_dict(meta: dict) -> dict:
        return {
            "meta": meta,
            "writer_q": None,
            "writer_thread": None,
            "fatal_error": None,
            "dirty_chunks": 0,
            "last_flush": time.monotonic(),
        }

    def _ensure_writer(self, upload_id: str, sess: dict) -> queue.Queue:
        q = sess.get("writer_q")
        t = sess.get("writer_thread")
        if q is not None and t is not None and t.is_alive():
            return q
        part_file = self._part_path(upload_id)
        q = queue.Queue(maxsize=WRITER_QUEUE_MAX)
        sess["writer_q"] = q
        sess["fatal_error"] = None

        def _writer_loop() -> None:
            fh = None
            try:
                fh = open(part_file, "r+b", buffering=0)
                while True:
                    job = q.get()
                    if job is None:
                        break
                    offset, payload = job
                    fh.seek(offset)
                    fh.write(payload)
            except OSError as e:
                sess["fatal_error"] = _map_write_error(e)
                while True:
                    try:
                        nxt = q.get_nowait()
                        if nxt is None:
                            break
                    except queue.Empty:
                        break
            finally:
                if fh is not None:
                    try:
                        fh.close()
                    except OSError:
                        pass

        writer_thread = threading.Thread(
            target=_writer_loop,
            daemon=True,
            name=f"wup-writer-{upload_id[:6]}",
        )
        sess["writer_thread"] = writer_thread
        writer_thread.start()
        return q

    @staticmethod
    def _stop_writer(sess: dict) -> None:
        q = sess.get("writer_q")
        t = sess.get("writer_thread")
        sess["writer_q"] = None
        sess["writer_thread"] = None
        if q is not None and t is not None and t.is_alive():
            while t.is_alive():
                try:
                    q.put(None, timeout=0.2)
                    break
                except queue.Full:
                    if sess.get("fatal_error") is not None:
                        break
            t.join(timeout=30.0)

    def close_all(self) -> None:
        with self._guard:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            self._stop_writer(s)

    def __del__(self) -> None:
        try:
            self.close_all()
        except Exception:
            pass

    def _lock_for(self, upload_id: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(upload_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[upload_id] = lock
            return lock

    def _meta_path(self, upload_id: str) -> Path:
        return self.tmp_dir / f"{upload_id}.part.json"

    def _part_path(self, upload_id: str) -> Path:
        return self.tmp_dir / f"{upload_id}.part"

    def _flush_meta(self, meta_file: Path, meta: dict) -> None:
        disk_meta = dict(meta)
        disk_meta["received"] = sorted(meta["received"])
        tmp_meta = meta_file.with_suffix(".json.tmp")
        tmp_meta.write_text(json.dumps(disk_meta), encoding="utf-8")
        os.replace(tmp_meta, meta_file)

    def _load_session(self, upload_id: str) -> dict:
        sess = self._sessions.get(upload_id)
        if sess is not None:
            return sess
        meta_file = self._meta_path(upload_id)
        part_file = self._part_path(upload_id)
        if not meta_file.is_file() or not part_file.is_file():
            raise ValueError("Upload session not found")
        raw = json.loads(meta_file.read_text(encoding="utf-8"))
        raw["received"] = set(raw.get("received", []))
        sess = self._new_session_dict(raw)
        self._sessions[upload_id] = sess
        return sess

    def init_upload(
        self,
        rel_path: str,
        filename: str,
        size: int,
        last_modified: int,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> dict:
        target_dir = safe_resolve(self.root_dir, rel_path)
        if target_dir is None or not target_dir.is_dir():
            raise ValueError("Invalid upload directory")
        clean_name = Path(filename).name
        if not clean_name or clean_name in (".", ".."):
            raise ValueError("Invalid filename")
        if size < 0 or chunk_size <= 0:
            raise ValueError("Invalid size or chunk_size")
        if (
            sys.platform == "win32"
            and win_native is not None
            and size >= win_native.FAT32_MAX_BYTES
            and win_native.get_volume_filesystem(target_dir) == "FAT32"
        ):
            raise ValueError("FAT32 drive max file size is 4 GB — choose an NTFS/exFAT folder")

        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        rel_norm = str(target_dir.relative_to(self.root_dir)).replace("\\", "/")
        if rel_norm == ".":
            rel_norm = ""

        key = f"{rel_norm}|{clean_name}|{size}|{last_modified}|{chunk_size}"
        upload_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        total_chunks = 0 if size == 0 else math.ceil(size / chunk_size)

        with self._lock_for(upload_id):
            meta_file = self._meta_path(upload_id)
            part_file = self._part_path(upload_id)
            sess = self._sessions.get(upload_id)
            if sess is not None and part_file.is_file():
                meta = sess["meta"]
                if (
                    meta.get("size") == size
                    and meta.get("chunk_size") == chunk_size
                    and meta.get("filename") == clean_name
                    and meta.get("rel_path") == rel_norm
                ):
                    return {
                        "upload_id": upload_id,
                        "chunk_size": chunk_size,
                        "total_chunks": total_chunks,
                        "received": sorted(meta["received"]),
                    }
            if meta_file.is_file() and part_file.is_file():
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                if (
                    meta.get("size") == size
                    and meta.get("chunk_size") == chunk_size
                    and meta.get("filename") == clean_name
                    and meta.get("rel_path") == rel_norm
                ):
                    with open(part_file, "r+b") as pf:
                        _set_ntfs_sparse(pf, True)
                    rec = set(meta.get("received", []))
                    meta["received"] = rec
                    self._sessions[upload_id] = self._new_session_dict(meta)
                    return {
                        "upload_id": upload_id,
                        "chunk_size": chunk_size,
                        "total_chunks": total_chunks,
                        "received": sorted(rec),
                    }

            if sess is not None:
                self._stop_writer(sess)

            # Mark .part sparse on NTFS (<1ms init; avoids CPython _chsize_s zero-fill and out-of-order gap stalls)
            with open(part_file, "wb") as pf:
                _set_ntfs_sparse(pf, True)

            meta = {
                "upload_id": upload_id,
                "rel_path": rel_norm,
                "filename": clean_name,
                "size": size,
                "chunk_size": chunk_size,
                "total_chunks": total_chunks,
                "received": set(),
            }
            self._sessions[upload_id] = self._new_session_dict(meta)
            self._flush_meta(meta_file, meta)
            return {
                "upload_id": upload_id,
                "chunk_size": chunk_size,
                "total_chunks": total_chunks,
                "received": [],
            }

    def write_chunk(self, upload_id: str, index: int, offset: int, data: bytes | bytearray | memoryview) -> dict:
        if not upload_id.isalnum() or len(upload_id) != 16:
            raise ValueError("Invalid upload_id")

        with self._lock_for(upload_id):
            sess = self._load_session(upload_id)
            fatal = sess.get("fatal_error")
            if fatal is not None:
                raise fatal
            meta = sess["meta"]
            total_chunks = meta["total_chunks"]
            chunk_size = meta["chunk_size"]
            total_size = meta["size"]

            if index < 0 or index >= total_chunks:
                raise ValueError("Chunk index out of range")
            expected_offset = index * chunk_size
            expected_len = min(chunk_size, total_size - expected_offset)
            if offset != expected_offset or len(data) != expected_len:
                raise ValueError(
                    f"Chunk mismatch: expected offset={expected_offset} len={expected_len}, "
                    f"got offset={offset} len={len(data)}"
                )

            q = self._ensure_writer(upload_id, sess)

        # Release per-upload lock BEFORE enqueueing so HTTP workers and disk writer overlap with backpressure.
        while True:
            fatal = sess.get("fatal_error")
            if fatal is not None:
                raise fatal
            try:
                q.put((offset, data), timeout=0.2)
                break
            except queue.Full:
                continue

        with self._lock_for(upload_id):
            fatal = sess.get("fatal_error")
            if fatal is not None:
                raise fatal
            meta = sess["meta"]
            received = meta["received"]
            received.add(index)
            sess["dirty_chunks"] += 1
            now = time.monotonic()
            if (
                sess["dirty_chunks"] >= 4
                or len(received) == total_chunks
                or (now - sess["last_flush"]) >= 1.0
            ):
                self._flush_meta(self._meta_path(upload_id), meta)
                sess["dirty_chunks"] = 0
                sess["last_flush"] = now
            return {"ok": True, "index": index, "received_count": len(received)}

    def complete_upload(self, upload_id: str) -> dict:
        if not upload_id.isalnum() or len(upload_id) != 16:
            raise ValueError("Invalid upload_id")

        with self._lock_for(upload_id):
            sess = self._load_session(upload_id)
            meta = sess["meta"]
            meta_file = self._meta_path(upload_id)
            part_file = self._part_path(upload_id)
            total_chunks = meta["total_chunks"]
            expected_size = meta["size"]
            received = meta["received"]

            if len(received) != total_chunks:
                raise ValueError(
                    f"Incomplete upload: {len(received)}/{total_chunks} chunks received"
                )
            self._stop_writer(sess)
            fatal = sess.get("fatal_error")
            if fatal is not None:
                raise fatal

            actual_size = part_file.stat().st_size
            if actual_size != expected_size:
                raise ValueError(
                    f"Size mismatch: expected {expected_size}, got {actual_size}"
                )

            target_dir = safe_resolve(self.root_dir, meta["rel_path"])
            if target_dir is None or not target_dir.is_dir():
                raise ValueError("Target directory disappeared")

            dest = unique_dest_path(target_dir, meta["filename"])
            os.replace(part_file, dest)
            meta_file.unlink(missing_ok=True)
            self._sessions.pop(upload_id, None)

        with self._guard:
            self._locks.pop(upload_id, None)

        return {"saved": dest.name, "size": expected_size, "rel_path": meta["rel_path"]}


class ClipboardStore:
    """Thread-safe 2-way text/link clipboard history."""

    def __init__(self, max_items: int = 30) -> None:
        self._lock = threading.Lock()
        self._max_items = max_items
        self._items: list[dict] = []

    def add(self, text: str, source: str = "laptop") -> dict:
        clean = text.strip()
        if not clean:
            raise ValueError("Teks kosong")
        if len(clean) > 65536:
            raise ValueError("Teks terlalu panjang (maks 64 KB)")
        is_url = clean.startswith(("http://", "https://")) and " " not in clean
        with self._lock:
            if self._items and self._items[0].get("kind", "text") == "text" and self._items[0]["text"] == clean:
                return dict(self._items[0])
            item = {
                "id": secrets.token_urlsafe(6),
                "kind": "text",
                "text": clean,
                "source": source,
                "is_url": is_url,
                "ts": int(time.time()),
            }
            self._items.insert(0, item)
            del self._items[self._max_items :]
            return dict(item)

    def add_image(self, name: str, url: str, size: int, digest: str = "", source: str = "laptop") -> dict:
        with self._lock:
            if digest and self._items and self._items[0].get("digest") == digest:
                return dict(self._items[0])
            item = {
                "id": secrets.token_urlsafe(6),
                "kind": "image",
                "text": name,
                "name": name,
                "url": url,
                "size": int(size),
                "digest": digest,
                "source": source,
                "is_url": False,
                "ts": int(time.time()),
            }
            self._items.insert(0, item)
            del self._items[self._max_items :]
            return dict(item)

    def list_items(self) -> list[dict]:
        with self._lock:
            return [dict(it) for it in self._items]

    def remove(self, item_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [it for it in self._items if it["id"] != item_id]
            return len(self._items) != before

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class ShelfQueue:
    """Staging queue for collecting files/folders across directories before sending together."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, Path] = {}

    def add_paths(self, paths: list[Path]) -> list[dict]:
        added = []
        with self._lock:
            for raw_path in paths:
                p = Path(raw_path).resolve()
                if not p.exists():
                    continue
                existing = next((t for t, ep in self._items.items() if ep == p), None)
                token = existing or secrets.token_urlsafe(6)
                self._items[token] = p
                added.append(self._serialize(token, p))
        return added

    def list_items(self) -> list[dict]:
        with self._lock:
            stale = [t for t, p in self._items.items() if not p.exists()]
            for t in stale:
                self._items.pop(t, None)
            return [self._serialize(t, p) for t, p in self._items.items()]

    def pop_all_paths(self) -> list[Path]:
        with self._lock:
            paths = [p for p in self._items.values() if p.exists()]
            self._items.clear()
            return paths

    def remove(self, item_id: str) -> bool:
        with self._lock:
            return self._items.pop(item_id, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    @staticmethod
    def _serialize(token: str, path: Path) -> dict:
        is_dir = path.is_dir()
        return {
            "id": token,
            "name": path.name,
            "path": str(path),
            "is_dir": is_dir,
            "size": None if is_dir else path.stat().st_size,
        }


def pack_paths_to_zip(paths: list[Path], dest_dir: Path, name_hint: str = "WirelessUP_pack") -> Path:
    """Pack one or more files/folders into a single ZIP without compressing already-compressed media."""
    valid = [Path(p).resolve() for p in paths if Path(p).exists()]
    if not valid:
        raise ValueError("Tidak ada file valid untuk dikemas")
    dest_dir.mkdir(parents=True, exist_ok=True)
    base_name = valid[0].stem if len(valid) == 1 else name_hint
    safe_base = "".join(c if c not in '\\/:*?"<>|' else "_" for c in base_name).strip() or "pack"
    out_zip = unique_dest_path(dest_dir, f"{safe_base}.zip")

    # ponytail: ZIP_STORED avoids single-threaded Python CPU deflate bottlenecks on LAN transfers.
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for src in valid:
            if src.is_file():
                zf.write(src, arcname=src.name)
            elif src.is_dir():
                for root_s, _, files in os.walk(src):
                    root_p = Path(root_s)
                    for fname in files:
                        fp = root_p / fname
                        rel = fp.relative_to(src.parent).as_posix()
                        zf.write(fp, arcname=rel)
    return out_zip


class TrustedDeviceStore:
    """Trusted LAN device registry with 4-digit PIN + 1-click PC approval and Forget / Forget All."""

    def __init__(self, initial_devices: list[dict] | None = None) -> None:
        self._lock = threading.Lock()
        self._devices: dict[str, dict] = {}
        self._pending: dict[str, dict] = {}
        self._approved_pickup: dict[str, dict] = {}
        for d in initial_devices or []:
            if isinstance(d, dict) and d.get("id") and d.get("token"):
                self._devices[str(d["id"])] = {
                    "id": str(d["id"]),
                    "name": str(d.get("name") or "Phone")[:60],
                    "token": str(d["token"]),
                    "ip": str(d.get("ip") or ""),
                    "first_seen": int(d.get("first_seen") or time.time()),
                    "last_seen": int(d.get("last_seen") or time.time()),
                }

    def _prune_expired(self, now: float) -> None:
        for k in [k for k, v in self._pending.items() if now > v["expires"]]:
            self._pending.pop(k, None)
        for k in [k for k, v in self._approved_pickup.items() if now > v["expires"]]:
            self._approved_pickup.pop(k, None)

    def create_pending(self, device_name: str, ip: str) -> dict:
        now = time.time()
        clean_name = (device_name or "Phone").strip()[:60] or "Phone"
        req_id = secrets.token_urlsafe(8)
        pin = f"{secrets.randbelow(10000):04d}"
        entry = {
            "request_id": req_id,
            "name": clean_name,
            "ip": ip,
            "pin": pin,
            "created_ts": int(now),
            "expires": now + 180.0,
        }
        with self._lock:
            self._prune_expired(now)
            self._pending[req_id] = entry
        return dict(entry)

    def _promote(self, pending: dict) -> dict:
        now_i = int(time.time())
        dev = {
            "id": secrets.token_urlsafe(6),
            "name": pending["name"],
            "token": secrets.token_hex(20),
            "ip": pending["ip"],
            "first_seen": now_i,
            "last_seen": now_i,
        }
        self._devices[dev["id"]] = dev
        return dict(dev)

    def verify_pin(self, request_id: str, pin: str) -> dict | None:
        now = time.time()
        clean_pin = str(pin or "").strip()
        with self._lock:
            self._prune_expired(now)
            pend = self._pending.get(request_id)
            if not pend or not secrets.compare_digest(pend["pin"], clean_pin):
                return None
            self._pending.pop(request_id, None)
            return self._promote(pend)

    def approve_pending(self, request_id: str) -> dict | None:
        now = time.time()
        with self._lock:
            self._prune_expired(now)
            pend = self._pending.pop(request_id, None)
            if not pend:
                return None
            dev = self._promote(pend)
            self._approved_pickup[request_id] = {"dev": dev, "expires": now + 120.0}
            return dev

    def poll_status(self, request_id: str) -> dict:
        now = time.time()
        with self._lock:
            self._prune_expired(now)
            picked = self._approved_pickup.pop(request_id, None)
            if picked:
                dev = picked["dev"]
                return {"paired": True, "device_id": dev["id"], "name": dev["name"], "token": dev["token"]}
            return {"paired": False, "pending": request_id in self._pending}

    def is_valid_token(self, token: str, ip: str = "") -> bool:
        if not token:
            return False
        with self._lock:
            for dev in self._devices.values():
                if secrets.compare_digest(dev["token"], token):
                    dev["last_seen"] = int(time.time())
                    if ip:
                        dev["ip"] = ip
                    return True
        return False

    def list_devices(self) -> list[dict]:
        with self._lock:
            out = [
                {
                    "id": d["id"],
                    "name": d["name"],
                    "ip": d["ip"],
                    "first_seen": d["first_seen"],
                    "last_seen": d["last_seen"],
                }
                for d in self._devices.values()
            ]
        out.sort(key=lambda x: x["last_seen"], reverse=True)
        return out

    def list_pending(self) -> list[dict]:
        now = time.time()
        with self._lock:
            self._prune_expired(now)
            return [
                {"request_id": p["request_id"], "name": p["name"], "ip": p["ip"], "pin": p["pin"], "created_ts": p["created_ts"]}
                for p in self._pending.values()
            ]

    def forget(self, device_id: str) -> bool:
        with self._lock:
            return self._devices.pop(device_id, None) is not None

    def forget_all(self) -> int:
        with self._lock:
            n = len(self._devices)
            self._devices.clear()
            self._pending.clear()
            self._approved_pickup.clear()
            return n

    def export_for_config(self) -> list[dict]:
        with self._lock:
            return [dict(d) for d in self._devices.values()]


class TransferHistory:
    """Thread-safe ring buffer of the last 20 transfers (Open / Re-send / Delete)."""

    def __init__(self, max_items: int = 20) -> None:
        self._lock = threading.Lock()
        self._max_items = max_items
        self._items: list[dict] = []

    def record(
        self,
        direction: str,
        name: str,
        size: int,
        mbps: float = 0.0,
        path: str = "",
        scope: str = "receive",
    ) -> dict:
        item = {
            "id": secrets.token_urlsafe(6),
            "direction": direction,
            "name": name,
            "size": int(size),
            "mbps": round(float(mbps), 1),
            "path": path,
            "scope": scope,
            "ts": int(time.time()),
        }
        with self._lock:
            self._items.insert(0, item)
            del self._items[self._max_items :]
        return dict(item)

    def list_items(self) -> list[dict]:
        with self._lock:
            return [dict(it) for it in self._items]

    def get(self, item_id: str) -> dict | None:
        with self._lock:
            for it in self._items:
                if it["id"] == item_id:
                    return dict(it)
        return None

    def remove(self, item_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [it for it in self._items if it["id"] != item_id]
            return len(self._items) != before

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


_OTP_KEYWORD_RE = re.compile(
    r"(otp|code|kode|verif|pin|passcode|token|auth|login|masuk|sandi|인증|코드|验证码|校验码|动态码)",
    re.IGNORECASE,
)
_OTP_DIGITS_RE = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")


def extract_otp_code(title: str, body: str) -> str:
    """Extract a 4-8 digit OTP code only when notification text includes verification keywords."""
    combined = f"{title or ''} {body or ''}"
    if not _OTP_KEYWORD_RE.search(combined):
        return ""
    m = _OTP_DIGITS_RE.search(combined)
    return m.group(1) if m else ""


class PhoneNotifStore:
    """Thread-safe store of recent mirrored phone notifications with extracted OTP codes."""

    def __init__(self, max_items: int = 15) -> None:
        self._lock = threading.Lock()
        self._max_items = max_items
        self._items: list[dict] = []

    def add(self, app: str, title: str, body: str) -> dict:
        clean_app = (app or "Phone").strip()[:60]
        clean_title = (title or "").strip()[:120]
        clean_body = (body or "").strip()[:400]
        otp = extract_otp_code(clean_title, clean_body)
        item = {
            "id": secrets.token_urlsafe(6),
            "app": clean_app,
            "title": clean_title,
            "body": clean_body,
            "otp": otp,
            "ts": int(time.time()),
        }
        with self._lock:
            if self._items and self._items[0]["title"] == clean_title and self._items[0]["body"] == clean_body:
                return dict(self._items[0])
            self._items.insert(0, item)
            del self._items[self._max_items :]
            return dict(item)

    def list_items(self) -> list[dict]:
        with self._lock:
            return [dict(it) for it in self._items]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
