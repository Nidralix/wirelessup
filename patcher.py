"""Zero-dependency Hot-Patch Manager for WirelessUP (Zero-Wait Staging, Zip-Slip Guard & Auto-Rollback)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

SHELL_MAJOR = 7
PAYLOAD_FILES: tuple[str, ...] = (
    "WirelessUP.py",
    "ui.html",
    "transfer.py",
    "updater.py",
    "win_native.py",
    "drop_ring.py",
    "drop_ring_gfx.py",
    "tray_win.py",
    "qr_svg.py",
    "usb_bridge.py",
    "discovery.py",
)
ALLOWED_EXTS: frozenset[str] = frozenset({".py", ".html", ".css", ".js", ".json", ".txt", ".svg"})
_TAG_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]")
_VER_NUM_RE = re.compile(r"\d+")


def default_patches_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "WirelessUP" / "patches"


def normalize_tag(tag: str) -> str:
    clean = _TAG_SAFE_RE.sub("", str(tag or "").strip())
    if not clean:
        return ""
    return clean if clean.startswith(("v", "V")) else f"v{clean}"


def parse_version(tag: str) -> tuple[int, ...]:
    nums = [int(x) for x in _VER_NUM_RE.findall(str(tag or ""))]
    return tuple(nums) if nums else (0,)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _log_patch(msg: str) -> None:
    try:
        log_path = Path(tempfile.gettempdir()) / "wirelessup.log"
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] patcher: {msg}\n")
    except OSError:
        pass


def build_pc_patch_zip(
    src_dir: Path,
    out_zip: Path,
    version: str,
    release_type: str = "small",
    min_shell_major: int = SHELL_MAJOR,
    urgent: bool = False,
) -> dict:
    """Package PC hot-patchable payload files + manifest.json into a deterministic ZIP."""
    src_dir = Path(src_dir).resolve()
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    ver = str(version).lstrip("vV")
    tag = normalize_tag(ver)
    file_hashes: dict[str, str] = {}
    entries: list[tuple[str, bytes]] = []
    for rel in PAYLOAD_FILES:
        p = src_dir / rel
        if not p.is_file():
            raise FileNotFoundError(f"Missing payload file: {p}")
        data = p.read_bytes()
        file_hashes[rel] = _sha256_bytes(data)
        entries.append((rel, data))

    manifest = {
        "platform": "pc",
        "version": ver,
        "tag": tag,
        "release_type": str(release_type or "small").lower(),
        "urgent": bool(urgent),
        "min_shell_major": int(min_shell_major),
        "files": file_hashes,
    }
    tmp = out_zip.with_suffix(out_zip.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
        for rel, data in entries:
            zf.writestr(rel, data)
    os.replace(tmp, out_zip)
    raw = out_zip.read_bytes()
    return {
        "path": str(out_zip.resolve()),
        "name": out_zip.name,
        "size": len(raw),
        "sha256": _sha256_bytes(raw),
        "files": file_hashes,
    }


def build_android_patch_zip(
    ui_dir: Path,
    out_zip: Path,
    version: str,
    release_type: str = "small",
    min_shell_major: int = SHELL_MAJOR,
    urgent: bool = False,
) -> dict:
    """Package Android hot-patchable Web/JS UI assets + manifest.json into a ZIP."""
    ui_dir = Path(ui_dir).resolve()
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    ver = str(version).lstrip("vV")
    tag = normalize_tag(ver)
    file_hashes: dict[str, str] = {}
    entries: list[tuple[str, bytes]] = []
    for p in sorted(ui_dir.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() not in ALLOWED_EXTS or p.suffix.lower() == ".py":
            continue
        rel = str(p.relative_to(ui_dir)).replace("\\", "/")
        data = p.read_bytes()
        file_hashes[rel] = _sha256_bytes(data)
        entries.append((rel, data))

    if "index.html" not in file_hashes:
        raise FileNotFoundError(f"Missing index.html in {ui_dir}")

    manifest = {
        "platform": "android",
        "version": ver,
        "tag": tag,
        "release_type": str(release_type or "small").lower(),
        "urgent": bool(urgent),
        "min_shell_major": int(min_shell_major),
        "files": file_hashes,
    }
    tmp = out_zip.with_suffix(out_zip.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
        for rel, data in entries:
            zf.writestr(rel, data)
    os.replace(tmp, out_zip)
    raw = out_zip.read_bytes()
    return {
        "path": str(out_zip.resolve()),
        "name": out_zip.name,
        "size": len(raw),
        "sha256": _sha256_bytes(raw),
        "files": file_hashes,
    }


class PatchManager:
    """Manages zero-wait background patch staging, atomic promotion, rollback, and max-3 retention."""

    def __init__(self, patches_dir: Path | None = None, shell_major: int = SHELL_MAJOR, max_keep: int = 3) -> None:
        self.patches_dir = Path(patches_dir) if patches_dir is not None else default_patches_dir()
        self.shell_major = int(shell_major)
        self.max_keep = max(1, int(max_keep))
        self.active_file = self.patches_dir / "active_patch.json"
        self.pending_file = self.patches_dir / "pending_patch.json"

    def get_active_state(self) -> dict:
        raw = _read_json(self.active_file)
        return {
            "active_tag": normalize_tag(raw.get("active_tag", "")),
            "previous_tag": normalize_tag(raw.get("previous_tag", "")),
            "shell_major": int(raw.get("shell_major", self.shell_major) or self.shell_major),
            "pending_verify": bool(raw.get("pending_verify", False)),
            "updated_at": int(raw.get("updated_at", 0) or 0),
        }

    def get_pending_tag(self) -> str:
        raw = _read_json(self.pending_file)
        tag = normalize_tag(raw.get("pending_tag", ""))
        if not tag or self.is_broken(tag) or not self._is_valid_patch_dir(self.patches_dir / tag):
            return ""
        return tag

    def get_active_dir(self) -> Path | None:
        tag = self.get_active_state()["active_tag"]
        if not tag or self.is_broken(tag):
            return None
        d = self.patches_dir / tag
        return d if self._is_valid_patch_dir(d) else None

    def is_broken(self, tag: str) -> bool:
        norm = normalize_tag(tag)
        if not norm:
            return False
        return (self.patches_dir / norm / ".broken").is_file()

    def _is_valid_patch_dir(self, d: Path) -> bool:
        return d.is_dir() and (d / "manifest.json").is_file() and (d / "ui.html").is_file() and not (d / ".broken").is_file()

    def read_manifest(self, tag: str) -> dict:
        norm = normalize_tag(tag)
        if not norm:
            return {}
        return _read_json(self.patches_dir / norm / "manifest.json")

    def list_installed_patches(self) -> list[dict]:
        if not self.patches_dir.is_dir():
            return []
        found: list[dict] = []
        for entry in self.patches_dir.iterdir():
            if not entry.is_dir() or entry.name.endswith(".tmp"):
                continue
            tag = normalize_tag(entry.name)
            if not tag or not self._is_valid_patch_dir(entry):
                continue
            mf = _read_json(entry / "manifest.json")
            found.append({
                "tag": tag,
                "version": str(mf.get("version") or tag.lstrip("vV")),
                "release_type": str(mf.get("release_type") or "small"),
                "path": str(entry.resolve()),
            })
        found.sort(key=lambda item: parse_version(item["tag"]), reverse=True)
        return found

    def _validate_and_extract_zip(self, zip_bytes: bytes, dest_tmp: Path) -> dict:
        if len(zip_bytes) < 4 or not zip_bytes.startswith(b"PK\x03\x04"):
            raise ValueError("Invalid ZIP header")
        if dest_tmp.exists():
            shutil.rmtree(dest_tmp, ignore_errors=True)
        dest_tmp.mkdir(parents=True, exist_ok=True)
        root_res = dest_tmp.resolve()

        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = zf.namelist()
            if "manifest.json" not in names:
                raise ValueError("Patch archive missing manifest.json")
            for info in zf.infolist():
                if info.is_dir():
                    continue
                member = info.filename.replace("\\", "/")
                if member.startswith("/") or ":" in member or ".." in member.split("/"):
                    raise ValueError(f"Unsafe Zip-Slip path: {info.filename}")
                target = (root_res / member).resolve()
                if not target.is_relative_to(root_res):
                    raise ValueError(f"Unsafe extraction path: {info.filename}")
                if target.suffix.lower() not in ALLOWED_EXTS:
                    raise ValueError(f"Disallowed file type in patch: {target.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))

        mf = _read_json(root_res / "manifest.json")
        min_major = int(mf.get("min_shell_major", 0) or 0)
        if min_major > self.shell_major:
            raise ValueError(f"Patch requires Shell v{min_major}.x (current Shell v{self.shell_major}.x)")
        files_map = mf.get("files")
        if not isinstance(files_map, dict) or not files_map:
            raise ValueError("Patch manifest missing files checksum map")
        for rel, expected_hash in files_map.items():
            fp = (root_res / str(rel)).resolve()
            if not fp.is_relative_to(root_res) or not fp.is_file():
                raise ValueError(f"Manifest file missing: {rel}")
            if _sha256_bytes(fp.read_bytes()) != str(expected_hash).lower():
                raise ValueError(f"File SHA-256 mismatch for {rel}")
        return mf

    def stage_patch_bytes(self, tag: str, zip_bytes: bytes, expected_sha256: str = "") -> Path:
        """Verify SHA-256 & Zip-Slip, extract atomically to patches/<tag>, and write pending_patch.json."""
        norm = normalize_tag(tag)
        if not norm:
            raise ValueError("Invalid patch tag")
        if self.is_broken(norm):
            raise ValueError(f"Patch {norm} is blacklisted as broken")
        if expected_sha256:
            if _sha256_bytes(zip_bytes) != expected_sha256.lower():
                raise ValueError(f"Patch archive SHA-256 mismatch for {norm}")

        self.patches_dir.mkdir(parents=True, exist_ok=True)
        final_dir = self.patches_dir / norm
        tmp_dir = self.patches_dir / f".{norm}.{os.getpid()}.tmp"
        try:
            self._validate_and_extract_zip(zip_bytes, tmp_dir)
            if final_dir.exists():
                backup_old = self.patches_dir / f".{norm}.old.{os.getpid()}.tmp"
                if backup_old.exists():
                    shutil.rmtree(backup_old, ignore_errors=True)
                os.replace(final_dir, backup_old)
                os.replace(tmp_dir, final_dir)
                shutil.rmtree(backup_old, ignore_errors=True)
            else:
                os.replace(tmp_dir, final_dir)
        except Exception:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

        _atomic_write_json(self.pending_file, {
            "pending_tag": norm,
            "staged_at": int(time.time()),
        })
        self.prune_old_patches()
        return final_dir

    def promote_pending(self) -> str:
        """Promote pending_patch.json -> active_patch.json in <10ms on next boot or manual apply."""
        pend = self.get_pending_tag()
        if not pend:
            return ""
        cur = self.get_active_state()
        prev = cur["active_tag"] if cur["active_tag"] != pend else cur["previous_tag"]
        _atomic_write_json(self.active_file, {
            "active_tag": pend,
            "previous_tag": prev,
            "shell_major": self.shell_major,
            "pending_verify": True,
            "updated_at": int(time.time()),
        })
        try:
            self.pending_file.unlink(missing_ok=True)
        except OSError:
            pass
        self.prune_old_patches()
        return pend

    def confirm_boot_healthy(self, tag: str = "") -> None:
        st = self.get_active_state()
        if not st["pending_verify"]:
            return
        if tag and normalize_tag(tag) != st["active_tag"]:
            return
        st["pending_verify"] = False
        st["updated_at"] = int(time.time())
        _atomic_write_json(self.active_file, st)

    def switch_active_patch(self, tag: str) -> dict:
        """Instantly switch/rollback active_patch.json to a cached patch tag or '' (bundled EXE)."""
        norm = normalize_tag(tag) if tag else ""
        if norm:
            if self.is_broken(norm):
                raise ValueError(f"Patch {norm} is marked broken")
            if not self._is_valid_patch_dir(self.patches_dir / norm):
                raise ValueError(f"Patch {norm} is not installed locally")
        cur = self.get_active_state()
        prev = cur["active_tag"] if cur["active_tag"] != norm else cur["previous_tag"]
        new_st = {
            "active_tag": norm,
            "previous_tag": prev,
            "shell_major": self.shell_major,
            "pending_verify": bool(norm),
            "updated_at": int(time.time()),
        }
        _atomic_write_json(self.active_file, new_st)
        try:
            if self.get_pending_tag() == norm:
                self.pending_file.unlink(missing_ok=True)
        except OSError:
            pass
        return new_st

    def mark_broken_and_fallback(self, bad_tag: str, reason: str = "") -> str:
        """Quarantine a crashing patch (.broken) and automatically roll back to previous stable patch or bundled."""
        norm = normalize_tag(bad_tag)
        if norm:
            bad_dir = self.patches_dir / norm
            try:
                bad_dir.mkdir(parents=True, exist_ok=True)
                (bad_dir / ".broken").write_text(f"{int(time.time())}: {reason}\n", encoding="utf-8")
            except OSError:
                pass
            _log_patch(f"quarantined broken patch {norm}: {reason}")

        cur = self.get_active_state()
        cand = cur["previous_tag"]
        if cand and cand != norm and not self.is_broken(cand) and self._is_valid_patch_dir(self.patches_dir / cand):
            fallback = cand
        else:
            fallback = ""
        _atomic_write_json(self.active_file, {
            "active_tag": fallback,
            "previous_tag": "",
            "shell_major": self.shell_major,
            "pending_verify": False,
            "updated_at": int(time.time()),
        })
        try:
            if self.get_pending_tag() == norm:
                self.pending_file.unlink(missing_ok=True)
        except OSError:
            pass
        return fallback

    def prune_old_patches(self) -> None:
        """Retain at most max_keep newest healthy patches, never removing active/pending/previous."""
        installed = self.list_installed_patches()
        if len(installed) <= self.max_keep:
            return
        st = self.get_active_state()
        protected = {t for t in (st["active_tag"], st["previous_tag"], self.get_pending_tag()) if t}
        kept = 0
        for item in installed:
            tag = item["tag"]
            if kept < self.max_keep or tag in protected:
                kept += 1
                continue
            try:
                shutil.rmtree(Path(item["path"]), ignore_errors=True)
            except OSError:
                pass

    def only_ui_changed(self, tag_a: str, tag_b: str) -> bool:
        """Return True if two patch manifests have identical .py hashes (only ui.html changed)."""
        ma = self.read_manifest(tag_a).get("files") or {}
        mb = self.read_manifest(tag_b).get("files") or {}
        if not ma or not mb:
            return False
        py_keys = {k for k in set(ma) | set(mb) if str(k).endswith(".py")}
        return all(ma.get(k) == mb.get(k) for k in py_keys)
