"""Core transfer primitives: zero-copy shares, SSE pub/sub, resumable parallel uploads."""

from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import secrets
import threading
import urllib.parse
from pathlib import Path

STREAM_BUF_SIZE = 4 * 1024 * 1024      # 4 MB zero-alloc streaming buffer
DEFAULT_CHUNK_SIZE = 8 * 1024 * 1024   # 8 MB per parallel upload chunk
TMP_DIR_NAME = ".wirelessup_tmp"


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


def load_config(config_path: Path, default_dir: Path) -> dict[str, str]:
    """Load portable config; fall back to default_dir if paths do not exist on this PC."""
    fallback = str(default_dir.resolve())
    raw: dict = {}
    if config_path.is_file():
        try:
            parsed = json.loads(config_path.read_text(encoding="utf-8"))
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

    return {
        "receive_dir": valid_dir("receive_dir"),
        "share_dir": valid_dir("share_dir"),
        "last_pick_dir": valid_dir("last_pick_dir"),
    }


def save_config(config_path: Path, data: dict[str, str]) -> None:
    payload = {
        "receive_dir": str(data.get("receive_dir", "")),
        "share_dir": str(data.get("share_dir", "")),
        "last_pick_dir": str(data.get("last_pick_dir", "")),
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

    def add_paths(self, paths: list[Path]) -> list[dict]:
        added = []
        with self._lock:
            for raw_path in paths:
                p = Path(raw_path).resolve()
                if not p.is_file():
                    continue
                # Reuse existing token if exact same file is already shared
                existing = next((t for t, ep in self._items.items() if ep == p), None)
                token = existing or secrets.token_urlsafe(8)
                self._items[token] = p
                added.append(self._serialize(token, p))
        return added

    def list_items(self) -> list[dict]:
        with self._lock:
            stale = [t for t, p in self._items.items() if not p.is_file()]
            for t in stale:
                self._items.pop(t, None)
            return [self._serialize(t, p) for t, p in self._items.items()]

    def get_path(self, token: str) -> Path | None:
        with self._lock:
            p = self._items.get(token)
        return p if (p and p.is_file()) else None

    def remove(self, token: str) -> bool:
        with self._lock:
            return self._items.pop(token, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    @staticmethod
    def _serialize(token: str, path: Path) -> dict:
        return {
            "id": token,
            "name": path.name,
            "size": path.stat().st_size,
            "url": f"/api/shared/{urllib.parse.quote(token)}",
        }


class ChunkedUploadManager:
    """Resumable, out-of-order parallel chunked upload manager.

    Stores in-flight `.part` and `.part.json` files inside `root_dir/.wirelessup_tmp`
    so final completion is an instant O(1) same-drive `os.replace()` even for 10+ GB files.
    """

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()
        self.tmp_dir = self.root_dir / TMP_DIR_NAME
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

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
            if meta_file.is_file() and part_file.is_file():
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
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
                        "received": sorted(meta.get("received", [])),
                    }

            part_file.write_bytes(b"")
            meta = {
                "upload_id": upload_id,
                "rel_path": rel_norm,
                "filename": clean_name,
                "size": size,
                "chunk_size": chunk_size,
                "total_chunks": total_chunks,
                "received": [],
            }
            meta_file.write_text(json.dumps(meta), encoding="utf-8")
            return {
                "upload_id": upload_id,
                "chunk_size": chunk_size,
                "total_chunks": total_chunks,
                "received": [],
            }

    def write_chunk(self, upload_id: str, index: int, offset: int, data: bytes) -> dict:
        if not upload_id.isalnum() or len(upload_id) != 16:
            raise ValueError("Invalid upload_id")

        # ponytail: per-upload lock wraps only the SSD seek+write (~5ms); socket reads run fully parallel.
        with self._lock_for(upload_id):
            meta_file = self._meta_path(upload_id)
            part_file = self._part_path(upload_id)
            if not meta_file.is_file() or not part_file.is_file():
                raise ValueError("Upload session not found")

            meta = json.loads(meta_file.read_text(encoding="utf-8"))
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

            with open(part_file, "r+b") as f:
                f.seek(offset)
                f.write(data)

            received = set(meta["received"])
            received.add(index)
            meta["received"] = sorted(received)
            meta_file.write_text(json.dumps(meta), encoding="utf-8")
            return {"ok": True, "index": index, "received_count": len(received)}

    def complete_upload(self, upload_id: str) -> dict:
        if not upload_id.isalnum() or len(upload_id) != 16:
            raise ValueError("Invalid upload_id")

        with self._lock_for(upload_id):
            meta_file = self._meta_path(upload_id)
            part_file = self._part_path(upload_id)
            if not meta_file.is_file() or not part_file.is_file():
                raise ValueError("Upload session not found")

            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            total_chunks = meta["total_chunks"]
            expected_size = meta["size"]
            received = set(meta["received"])

            if len(received) != total_chunks:
                raise ValueError(
                    f"Incomplete upload: {len(received)}/{total_chunks} chunks received"
                )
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

        with self._guard:
            self._locks.pop(upload_id, None)

        return {"saved": dest.name, "size": expected_size}
