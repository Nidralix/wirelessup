"""Portable automatic USB Tunnel (adb reverse) for 100+ MB/s wired Android transfers."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable


def find_adb_exe(app_dir: Path | None = None) -> Path | None:
    """Locate adb.exe portably across PATH, app folder, and Android SDK environment variables."""
    which = shutil.which("adb")
    if which and Path(which).is_file():
        return Path(which).resolve()

    exe_name = "adb.exe" if sys.platform == "win32" else "adb"
    candidates: list[Path] = []
    if app_dir is not None:
        candidates.append(Path(app_dir) / exe_name)
        candidates.append(Path(app_dir) / "platform-tools" / exe_name)
    for env_key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(env_key, "").strip()
        if val:
            candidates.append(Path(val) / "platform-tools" / exe_name)
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "Android" / "Sdk" / "platform-tools" / exe_name)
    for root_drive in ("C:\\Android", "D:\\Android"):
        candidates.append(Path(root_drive) / "platform-tools" / exe_name)

    for c in candidates:
        try:
            if c.is_file():
                return c.resolve()
        except OSError:
            continue
    return None


def parse_adb_devices(output: str) -> list[str]:
    """Return authorized connected device serials from `adb devices` stdout."""
    serials: list[str] = []
    for line in (output or "").splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            serials.append(parts[0])
    return serials


class UsbTunnelMonitor:
    """Polls USB-connected Android devices and automatically maintains `adb reverse tcp:<port>`."""

    def __init__(
        self,
        port: int,
        is_enabled: Callable[[], bool],
        app_dir: Path | None = None,
        on_change: Callable[[list[str]], None] | None = None,
        poll_sec: float = 3.0,
    ) -> None:
        self._port = port
        self._is_enabled = is_enabled
        self._app_dir = app_dir
        self._on_change = on_change
        self._poll_sec = poll_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_serials: list[str] = []
        self._adb_path: Path | None = None

    @property
    def active_serials(self) -> list[str]:
        return list(self._active_serials)

    @property
    def adb_available(self) -> bool:
        if self._adb_path is None:
            self._adb_path = find_adb_exe(self._app_dir)
        return self._adb_path is not None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WirelessUP-USB")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run_adb(self, adb: Path, *args: str) -> str:
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        proc = subprocess.run(
            [str(adb), *args],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
            creationflags=flags,
        )
        return proc.stdout if proc.returncode == 0 else ""

    def _loop(self) -> None:
        bridged: set[str] = set()
        while not self._stop.is_set():
            if not self._is_enabled():
                if self._active_serials:
                    self._active_serials = []
                    bridged.clear()
                    if callable(self._on_change):
                        self._on_change([])
                self._stop.wait(self._poll_sec)
                continue

            adb = self._adb_path or find_adb_exe(self._app_dir)
            self._adb_path = adb
            if adb is None:
                self._stop.wait(10.0)
                continue

            try:
                out = self._run_adb(adb, "devices")
                serials = parse_adb_devices(out)
                for s in serials:
                    if s not in bridged:
                        self._run_adb(adb, "-s", s, "reverse", f"tcp:{self._port}", f"tcp:{self._port}")
                        bridged.add(s)
                bridged.intersection_update(serials)
                if serials != self._active_serials:
                    self._active_serials = list(serials)
                    if callable(self._on_change):
                        self._on_change(list(serials))
            except Exception:
                pass
            self._stop.wait(self._poll_sec)
