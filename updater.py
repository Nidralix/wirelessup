"""Zero-dependency GitHub Releases Version Manager (Update, Stay, Rollback & LAN APK cache)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_SLUG = "Nidralix/wirelessup"
USER_AGENT = "WirelessUP-Updater/7.0"
_TAG_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]")
_VER_NUM_RE = re.compile(r"\d+")
_RELEASE_TYPE_RE = re.compile(r"release_type\s*[:=]\s*(major|small)\b", re.IGNORECASE)
_URGENT_RE = re.compile(r"urgent\s*[:=]\s*(true|1|yes)\b", re.IGNORECASE)


def default_cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "WirelessUP" / "versions"


def normalize_tag(tag: str) -> str:
    clean = _TAG_SAFE_RE.sub("", str(tag or "").strip())
    if not clean:
        return ""
    return clean if clean.startswith(("v", "V")) else f"v{clean}"


def parse_version(tag: str) -> tuple[int, ...]:
    nums = [int(x) for x in _VER_NUM_RE.findall(str(tag or ""))]
    return tuple(nums) if nums else (0,)


def extract_release_type(release_body: str) -> str:
    if not release_body:
        return ""
    m = _RELEASE_TYPE_RE.search(release_body)
    return m.group(1).lower() if m else ""


def extract_urgent_flag(release_body: str) -> bool:
    if not release_body:
        return False
    return bool(_URGENT_RE.search(release_body))


def classify_update_type(current_version: str, target_version: str, release_body: str = "") -> str:
    explicit = extract_release_type(release_body)
    if explicit in ("major", "small"):
        return explicit
    cur_major = parse_version(current_version)[0]
    tgt_major = parse_version(target_version)[0]
    return "major" if tgt_major > cur_major else "small"


def determine_tour_trigger(
    current_version: str,
    last_tour_major_version: int,
    release_type: str = "auto",
    last_tour_tag: str = "",
) -> str:
    """Decide whether to auto-launch walkthrough: 'onboarding' | 'major_update' | 'none'."""
    try:
        seen_major = int(last_tour_major_version or 0)
    except (TypeError, ValueError):
        seen_major = 0
    if seen_major <= 0:
        return "onboarding"
    cur_major = parse_version(current_version)[0]
    cur_tag = normalize_tag(current_version)
    seen_tag = normalize_tag(last_tour_tag) if last_tour_tag else ""
    if cur_major > seen_major:
        return "major_update"
    if str(release_type or "").lower() == "major" and cur_tag and cur_tag != seen_tag:
        return "major_update"
    return "none"


def extract_expected_sha256(release_body: str, asset_name: str) -> str:
    if not release_body or not asset_name:
        return ""
    target = asset_name.lower()
    for line in release_body.splitlines():
        if target in line.lower():
            m = re.search(r"\b([a-fA-F0-9]{64})\b", line)
            if m:
                return m.group(1).lower()
    return ""


def verify_binary_bytes(data: bytes, kind: str, expected_sha256: str = "") -> bool:
    if len(data) < 4:
        return False
    if kind == "exe" and not data.startswith(b"MZ"):
        return False
    if kind in ("apk", "pc_patch", "android_patch", "patch") and not data.startswith(b"PK\x03\x04"):
        return False
    if expected_sha256:
        actual = hashlib.sha256(data).hexdigest().lower()
        return actual == expected_sha256.lower()
    return True


def classify_fetch_error(exc: Exception) -> tuple[str, str]:
    """Map raw network/HTTP/SSL exceptions to (semantic_code, plain_language_message)."""
    reason = getattr(exc, "reason", None)
    raw_low = f"{type(exc).__name__} {exc} {type(reason).__name__ if reason else ''} {reason or ''}".lower()

    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (403, 429):
            return (
                "rate_limit",
                "GitHub API rate limit reached. Wait a few minutes before retrying, or use locally cached versions below.",
            )
        if exc.code >= 500:
            return (
                "timeout_reset",
                "GitHub Releases is temporarily unavailable. Please retry in a moment.",
            )

    if isinstance(exc, ssl.SSLError) or isinstance(reason, ssl.SSLError) or any(
        k in raw_low for k in ("sslerror", "certificate_verify_failed", "wrong_version_number", "handshake")
    ):
        return (
            "ssl_captive",
            "Secure connection blocked (SSL error or Wi-Fi captive portal). Check your network sign-in and retry.",
        )

    if isinstance(exc, socket.gaierror) or isinstance(reason, socket.gaierror) or any(
        k in raw_low for k in ("getaddrinfo", "11001", "name or service", "nodename", "temporary failure in name")
    ):
        return (
            "offline_dns",
            "Offline or DNS unavailable — cannot reach GitHub right now. Cached local versions remain available for offline rollback.",
        )

    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionResetError, ConnectionRefusedError)) or isinstance(
        reason, (TimeoutError, socket.timeout, ConnectionResetError, ConnectionRefusedError)
    ) or any(k in raw_low for k in ("timed out", "timeout", "10054", "connection reset", "forcibly closed", "refused")):
        return (
            "timeout_reset",
            "Connection to GitHub timed out or was interrupted. Check your internet connection and retry.",
        )

    return (
        "network_error",
        "Unable to reach GitHub Releases right now. Check your connection or use locally cached versions below.",
    )


def _log_updater_error(exc: Exception) -> None:
    try:
        log_path = Path(tempfile.gettempdir()) / "wirelessup.log"
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] updater fetch error: {type(exc).__name__}: {exc}\n")
    except OSError:
        pass


class VersionManager:
    """Fetches stable GitHub Releases, maintains a 3-version local EXE cache, and relays APKs over LAN."""

    def __init__(self, current_version: str, cache_dir: Path | None = None, repo: str = REPO_SLUG) -> None:
        self.current_version = str(current_version).lstrip("vV")
        self.current_tag = normalize_tag(self.current_version)
        self.cache_dir = Path(cache_dir) if cache_dir is not None else default_cache_dir()
        self.apk_cache_dir = self.cache_dir / "apk"
        self.repo = repo
        self._lock = threading.Lock()
        self._releases: list[dict] = []
        self._last_checked: int = 0
        self._last_error: str = ""
        self._last_error_code: str = ""
        self._last_check_silent: bool = False
        self._etag: str = ""

    def _http_get_json(self, url: str, timeout: float = 8.0, etag: str = "") -> list | dict | None:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
        }
        if etag:
            headers["If-None-Match"] = etag
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                new_etag = resp.headers.get("ETag", "")
                if new_etag:
                    with self._lock:
                        self._etag = new_etag
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as he:
            if he.code == 304:
                return None
            raise

    def _http_download(self, url: str, timeout: float = 60.0, on_progress=None) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            chunks: list[bytes] = []
            got = 0
            while True:
                buf = resp.read(65536)
                if not buf:
                    break
                chunks.append(buf)
                got += len(buf)
                if callable(on_progress):
                    try:
                        on_progress(got, total)
                    except Exception:
                        pass
            return b"".join(chunks)

    def fetch_releases(self, timeout: float = 8.0, silent: bool = False, retry_delay: float = 1.0) -> list[dict]:
        url = f"https://api.github.com/repos/{self.repo}/releases?per_page=15"
        with self._lock:
            cur_etag = self._etag

        last_exc: Exception | None = None
        raw: list | dict | None = None
        not_modified = False
        for attempt in range(2):
            try:
                raw = self._http_get_json(url, timeout=timeout, etag=cur_etag)
                not_modified = raw is None
                last_exc = None
                break
            except Exception as e:
                last_exc = e
                code, _ = classify_fetch_error(e)
                if attempt == 0 and code in ("offline_dns", "timeout_reset"):
                    if retry_delay > 0:
                        time.sleep(retry_delay)
                    continue
                break

        if last_exc is not None:
            _log_updater_error(last_exc)
            code, msg = classify_fetch_error(last_exc)
            with self._lock:
                self._last_error_code = code
                self._last_error = msg
                self._last_check_silent = bool(silent)
                return list(self._releases)

        if not_modified:
            with self._lock:
                self._last_checked = int(time.time())
                self._last_error = ""
                self._last_error_code = ""
                self._last_check_silent = bool(silent)
                return list(self._releases)

        if not isinstance(raw, list):
            raw = []
        parsed: list[dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            if item.get("draft") or item.get("prerelease"):
                continue
            tag = normalize_tag(item.get("tag_name", ""))
            if not tag:
                continue
            body = str(item.get("body") or "")
            exe_asset = None
            apk_asset = None
            pc_patch_asset = None
            android_patch_asset = None
            for a in item.get("assets") or []:
                name = str(a.get("name") or "")
                low = name.lower()
                if low.endswith(".exe") and exe_asset is None:
                    exe_asset = {
                        "name": name,
                        "size": int(a.get("size") or 0),
                        "url": str(a.get("browser_download_url") or ""),
                        "sha256": extract_expected_sha256(body, name),
                    }
                elif low.endswith(".apk") and apk_asset is None:
                    apk_asset = {
                        "name": name,
                        "size": int(a.get("size") or 0),
                        "url": str(a.get("browser_download_url") or ""),
                        "sha256": extract_expected_sha256(body, name),
                    }
                elif low.endswith(".zip") and ("android-patch" in low) and android_patch_asset is None:
                    android_patch_asset = {
                        "name": name,
                        "size": int(a.get("size") or 0),
                        "url": str(a.get("browser_download_url") or ""),
                        "sha256": extract_expected_sha256(body, name),
                    }
                elif low.endswith(".zip") and ("pc-patch" in low or "wirelessup-patch" in low) and pc_patch_asset is None:
                    pc_patch_asset = {
                        "name": name,
                        "size": int(a.get("size") or 0),
                        "url": str(a.get("browser_download_url") or ""),
                        "sha256": extract_expected_sha256(body, name),
                    }
            parsed.append({
                "tag": tag,
                "version": tag.lstrip("vV"),
                "release_type": classify_update_type(self.current_version, tag, body),
                "urgent": extract_urgent_flag(body),
                "published_at": str(item.get("published_at") or ""),
                "notes": body[:800],
                "exe": exe_asset,
                "apk": apk_asset,
                "pc_patch": pc_patch_asset,
                "android_patch": android_patch_asset,
            })
        parsed.sort(key=lambda r: parse_version(r["tag"]), reverse=True)
        with self._lock:
            self._releases = parsed
            self._last_checked = int(time.time())
            self._last_error = ""
            self._last_error_code = ""
            self._last_check_silent = bool(silent)
        return parsed

    def _exe_cache_path(self, tag: str) -> Path:
        return self.cache_dir / f"WirelessUP-{normalize_tag(tag)}.exe"

    def _apk_cache_path(self, tag: str) -> Path:
        return self.apk_cache_dir / f"WirelessUP-{normalize_tag(tag)}.apk"

    def _patch_cache_path(self, tag: str, kind: str) -> Path:
        prefix = "android-patch" if kind == "android_patch" else "pc-patch"
        return self.cache_dir / "patch_zips" / f"{prefix}-{normalize_tag(tag)}.zip"

    def list_cached_exes(self) -> list[dict]:
        if not self.cache_dir.is_dir():
            return []
        found: list[dict] = []
        for p in self.cache_dir.glob("WirelessUP-*.exe"):
            tag = p.stem[len("WirelessUP-") :]
            if not tag:
                continue
            try:
                sz = p.stat().st_size
            except OSError:
                continue
            found.append({"tag": normalize_tag(tag), "size": sz, "path": str(p)})
        found.sort(key=lambda c: parse_version(c["tag"]), reverse=True)
        return found

    def prune_exe_cache(self, keep: int = 3) -> None:
        cached = self.list_cached_exes()
        for stale in cached[keep:]:
            try:
                Path(stale["path"]).unlink(missing_ok=True)
            except OSError:
                pass

    def cache_current_exe(self, exe_path: Path | None = None) -> Path | None:
        src = Path(exe_path) if exe_path is not None else (Path(sys.executable) if getattr(sys, "frozen", False) else None)
        if src is None or not src.is_file() or src.suffix.lower() != ".exe":
            return None
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            dst = self._exe_cache_path(self.current_tag)
            if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
                shutil.copy2(src, dst)
            self.prune_exe_cache(keep=3)
            return dst
        except OSError:
            return None

    def get_status(self, skipped_version: str = "") -> dict:
        with self._lock:
            rels = [dict(r) for r in self._releases]
            last_checked = self._last_checked
            last_error = self._last_error
            last_error_code = self._last_error_code
            last_check_silent = self._last_check_silent
            etag_cached = bool(self._etag)

        cached_exes = self.list_cached_exes()
        cached_tags = {c["tag"] for c in cached_exes}
        cur_v = parse_version(self.current_version)
        skip_tag = normalize_tag(skipped_version) if skipped_version else ""

        merged: list[dict] = []
        seen: set[str] = set()
        for r in rels:
            tag = r["tag"]
            seen.add(tag)
            rv = parse_version(tag)
            rel_item = dict(r)
            rel_item["cached_exe"] = tag in cached_tags
            rel_item["cached_apk"] = self._apk_cache_path(tag).is_file()
            rel_item["relation"] = "current" if rv == cur_v else ("newer" if rv > cur_v else "older")
            merged.append(rel_item)

        # Include offline-cached versions not present in online list so rollback works offline
        for c in cached_exes:
            if c["tag"] in seen:
                continue
            rv = parse_version(c["tag"])
            merged.append({
                "tag": c["tag"],
                "version": c["tag"].lstrip("vV"),
                "release_type": classify_update_type(self.current_version, c["tag"], ""),
                "published_at": "",
                "notes": "Offline cached version",
                "exe": {"name": f"WirelessUP-{c['tag']}.exe", "size": c["size"], "url": "", "sha256": ""},
                "apk": None,
                "cached_exe": True,
                "cached_apk": self._apk_cache_path(c["tag"]).is_file(),
                "relation": "current" if rv == cur_v else ("newer" if rv > cur_v else "older"),
            })
        merged.sort(key=lambda r: parse_version(r["tag"]), reverse=True)

        latest_tag = rels[0]["tag"] if rels else ""
        update_available = bool(
            latest_tag
            and parse_version(latest_tag) > cur_v
            and latest_tag != skip_tag
        )
        return {
            "repo": self.repo,
            "current_version": self.current_version,
            "current_tag": self.current_tag,
            "latest_tag": latest_tag,
            "skipped_version": skip_tag,
            "update_available": update_available,
            "is_frozen": bool(getattr(sys, "frozen", False)),
            "last_checked": last_checked,
            "last_error": last_error,
            "last_error_code": last_error_code,
            "last_check_silent": last_check_silent,
            "etag_cached": etag_cached,
            "releases": merged,
            "cached_exes": cached_exes,
        }

    def download_asset(self, tag: str, kind: str = "exe", on_progress=None) -> Path:
        norm = normalize_tag(tag)
        if not norm:
            raise ValueError("Invalid version tag")
        if kind == "exe":
            cached = self._exe_cache_path(norm)
            if cached.is_file() and cached.stat().st_size > 1024:
                return cached
        elif kind == "apk":
            cached = self._apk_cache_path(norm)
            if cached.is_file() and cached.stat().st_size > 1024:
                return cached
        elif kind in ("pc_patch", "android_patch"):
            cached = self._patch_cache_path(norm, kind)
            if cached.is_file() and cached.stat().st_size > 128:
                return cached
        else:
            raise ValueError(f"Unsupported asset kind: {kind}")

        with self._lock:
            rel = next((r for r in self._releases if r["tag"] == norm), None)
        if rel is None:
            self.fetch_releases()
            with self._lock:
                rel = next((r for r in self._releases if r["tag"] == norm), None)
        if rel is None:
            raise ValueError(f"Release {norm} not found")

        asset = rel.get(kind)
        if not asset or not asset.get("url"):
            raise ValueError(f"No {kind.upper()} asset in release {norm}")

        raw = self._http_download(asset["url"], on_progress=on_progress)
        if not verify_binary_bytes(raw, kind, asset.get("sha256", "")):
            raise ValueError(f"Integrity verification failed for {norm} ({kind})")

        if kind == "exe":
            out_path = self._exe_cache_path(norm)
        elif kind == "apk":
            out_path = self._apk_cache_path(norm)
        else:
            out_path = self._patch_cache_path(norm, kind)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(out_path.suffix + ".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, out_path)
        if kind == "exe":
            self.prune_exe_cache(keep=3)
        return out_path

    @staticmethod
    def _clean_relaunch_env() -> dict[str, str]:
        env: dict[str, str] = {}
        drop_exact = {"TCL_LIBRARY", "TK_LIBRARY", "PYTHONHOME", "PYTHONPATH"}
        for k, v in os.environ.items():
            ku = k.upper()
            if ku.startswith(("_PYI_", "_MEI")) or ku in drop_exact:
                continue
            if ku == "PATH":
                parts = [p for p in v.split(os.pathsep) if "_MEI" not in p.upper()]
                env[k] = os.pathsep.join(parts)
            else:
                env[k] = v
        # Force PyInstaller 6.x bootloader to unpack cleanly instead of inheriting dying parent _MEI
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        return env

    @staticmethod
    def spawn_clean_relaunch(exe_path: Path, relaunch_args: list[str] | None = None) -> bool:
        """Launch a frozen EXE directly with a scrubbed PyInstaller environment (zero CMD windows)."""
        if not exe_path.is_file():
            return False
        cmd = [str(exe_path.resolve())] + list(relaunch_args or ["--tray", "--silent"])
        flags = (0x08000000 | 0x00000200) if sys.platform == "win32" else 0
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
            env=VersionManager._clean_relaunch_env(),
        )
        return True

    @staticmethod
    def spawn_windows_swap(new_exe: Path, current_exe: Path, pid: int, relaunch_args: list[str] | None = None) -> bool:
        """Spawn the new GUI-subsystem EXE directly in --_finish-swap mode (zero .cmd, zero cmd.exe, zero find)."""
        if sys.platform != "win32" or not new_exe.is_file():
            return False
        args = ["--_finish-swap", str(current_exe.resolve()), str(int(pid))] + list(relaunch_args or ["--tray", "--silent"])
        cmd = [str(new_exe.resolve())] + args
        # CREATE_NO_WINDOW (0x08000000) | CREATE_NEW_PROCESS_GROUP (0x00000200) — NEVER DETACHED_PROCESS
        creation_flags = 0x08000000 | 0x00000200
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=creation_flags,
            env=VersionManager._clean_relaunch_env(),
        )
        return True

    @staticmethod
    def run_finish_swap(dst_exe: Path, parent_pid: int, relaunch_args: list[str] | None = None) -> int:
        """Wait for old EXE PID via Win32 WaitForSingleObject, copy self over dst_exe, and relaunch cleanly."""
        if sys.platform == "win32" and parent_pid > 0:
            try:
                import ctypes
                SYNCHRONIZE = 0x00100000
                k32 = ctypes.windll.kernel32
                h_proc = k32.OpenProcess(SYNCHRONIZE, False, int(parent_pid))
                if h_proc:
                    try:
                        k32.WaitForSingleObject(h_proc, 15000)
                    finally:
                        k32.CloseHandle(h_proc)
            except Exception as e:
                _log_updater_error(e)

        src = Path(sys.executable).resolve()
        dst = Path(dst_exe).resolve()
        copied = False
        if src == dst:
            copied = True
        else:
            # Retry while PyInstaller's parent bootloader finishes releasing dst_exe image lock
            for _ in range(45):
                try:
                    tmp_dst = dst.with_suffix(".exe.new")
                    shutil.copy2(src, tmp_dst)
                    os.replace(tmp_dst, dst)
                    copied = True
                    break
                except OSError:
                    try:
                        shutil.copy2(src, dst)
                        copied = True
                        break
                    except OSError:
                        time.sleep(0.25)

        if not copied:
            _log_updater_error(RuntimeError(f"Failed to replace {dst} from {src}"))
            return 1

        VersionManager.spawn_clean_relaunch(dst, relaunch_args or ["--tray", "--silent"])
        return 0
