#!/usr/bin/env python3
"""Zero-Wait Bootloader Shell for WirelessUP (Instant Launch, Hot-Patch Promotion & Auto-Rollback)."""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import patcher

SHELL_MAJOR = patcher.SHELL_MAJOR
_PAYLOAD_MODS: frozenset[str] = frozenset(
    Path(f).stem for f in patcher.PAYLOAD_FILES if f.endswith(".py")
)


def _ensure_stdio_streams() -> None:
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


def _log_boot(msg: str) -> None:
    try:
        log_path = Path(tempfile.gettempdir()) / "wirelessup.log"
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] launcher: {msg}\n")
    except OSError:
        pass


class PatchDirFinder(importlib.abc.MetaPathFinder):
    """Loads hot-patched payload .py files ahead of PyInstaller's PyiFrozenImporter."""

    def __init__(self, patch_dir: Path) -> None:
        self.patch_dir = Path(patch_dir).resolve()

    def find_spec(self, fullname: str, path=None, target=None):
        if "." in fullname or fullname not in _PAYLOAD_MODS:
            return None
        candidate = self.patch_dir / f"{fullname}.py"
        if not candidate.is_file():
            return None
        return importlib.util.spec_from_file_location(fullname, str(candidate))


def _clear_payload_modules() -> None:
    for mod in list(_PAYLOAD_MODS):
        sys.modules.pop(mod, None)


def _install_patch_finder(patch_dir: Path | None) -> PatchDirFinder | None:
    sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, PatchDirFinder)]
    if patch_dir is None or not patch_dir.is_dir():
        os.environ.pop("WIRELESSUP_PATCH_DIR", None)
        os.environ.pop("WIRELESSUP_ACTIVE_PATCH_TAG", None)
        return None
    finder = PatchDirFinder(patch_dir)
    sys.meta_path.insert(0, finder)
    os.environ["WIRELESSUP_PATCH_DIR"] = str(patch_dir.resolve())
    return finder


def prepare_boot_patch(pm: patcher.PatchManager) -> str:
    """Zero-wait (<10ms) local promotion + crash-loop guard before loading payload."""
    promoted = pm.promote_pending()
    if promoted:
        return promoted
    st = pm.get_active_state()
    if st["active_tag"] and st["pending_verify"]:
        _log_boot(f"crash-loop guard triggered for {st['active_tag']} (previous boot did not confirm healthy)")
        return pm.mark_broken_and_fallback(
            st["active_tag"],
            reason="Previous boot crashed before confirming healthy",
        )
    return st["active_tag"]


def _maybe_run_urgent_splash(pm: patcher.PatchManager) -> None:
    """Run urgent pre-boot check ONLY when explicitly requested via --check-urgent (1.5s timeout + Skip)."""
    if "--check-urgent" not in sys.argv:
        return
    sys.argv[:] = [a for a in sys.argv if a != "--check-urgent"]
    import splash_win
    import updater

    splash = splash_win.PreBootSplash(title="WirelessUP", status="Checking urgent patch...")
    splash.start()
    done = threading.Event()

    def _worker() -> None:
        try:
            vm = updater.VersionManager(f"{SHELL_MAJOR}.0.0")
            rels = vm.fetch_releases(timeout=1.5, silent=False, retry_delay=0.0)
            if splash.skipped.is_set() or not rels:
                return
            top = rels[0]
            if (
                top.get("urgent")
                and top.get("release_type") == "small"
                and top.get("pc_patch")
                and not pm.is_broken(top["tag"])
                and pm.get_active_state()["active_tag"] != top["tag"]
            ):
                splash.update_progress(0, top["pc_patch"].get("size", 0), f"Downloading urgent patch {top['tag']}...")
                zp = vm.download_asset(
                    top["tag"],
                    kind="pc_patch",
                    on_progress=lambda d, t: splash.update_progress(d, t, f"Downloading urgent patch {top['tag']}..."),
                )
                pm.stage_patch_bytes(top["tag"], zp.read_bytes(), expected_sha256=top["pc_patch"].get("sha256", ""))
        except Exception as e:
            _log_boot(f"urgent check skipped: {e}")
        finally:
            done.set()
            splash.close()

    threading.Thread(target=_worker, daemon=True).start()
    while not done.is_set() and not splash.skipped.is_set():
        done.wait(timeout=0.05)
    splash.close()


def _boot_payload(pm: patcher.PatchManager, active_tag: str) -> None:
    patch_dir = pm.get_active_dir() if active_tag else None
    if patch_dir is None:
        active_tag = ""
    if active_tag:
        os.environ["WIRELESSUP_ACTIVE_PATCH_TAG"] = active_tag
    else:
        os.environ.pop("WIRELESSUP_ACTIVE_PATCH_TAG", None)

    _clear_payload_modules()
    _install_patch_finder(patch_dir)
    importlib.invalidate_caches()
    app_mod = importlib.import_module("WirelessUP")
    app_mod.start_server()


def main() -> None:
    _ensure_stdio_streams()

    # 1. Zero-CMD atomic binary swap handler (runs before any patch or server boot)
    if len(sys.argv) >= 4 and sys.argv[1] == "--_finish-swap":
        import updater

        dst_exe = Path(sys.argv[2])
        try:
            parent_pid = int(sys.argv[3])
        except ValueError:
            parent_pid = 0
        relaunch_args = sys.argv[4:] or ["--tray", "--silent"]
        sys.exit(updater.VersionManager.run_finish_swap(dst_exe, parent_pid, relaunch_args))

    # 2. Fast file/folder/exe picker helper (never runs splash or patch promotion)
    if len(sys.argv) >= 2 and sys.argv[1] in ("--_pick-files", "--_pick-dir", "--_pick-exe"):
        import WirelessUP

        init_dir = sys.argv[2] if len(sys.argv) >= 3 else ""
        sys.exit(WirelessUP._run_picker_helper(sys.argv[1], init_dir))

    # 3. Zero-Wait Instant Boot: promote pending_patch in <10ms, check crash-loop guard, boot!
    pm = patcher.PatchManager(shell_major=SHELL_MAJOR)
    _maybe_run_urgent_splash(pm)
    active_tag = prepare_boot_patch(pm)

    try:
        _boot_payload(pm, active_tag)
    except Exception as exc:
        if not active_tag:
            _log_boot(f"fatal bundled boot error: {exc!r}")
            raise
        _log_boot(f"patched payload {active_tag} crashed ({exc!r}) — rolling back automatically")
        fallback_tag = pm.mark_broken_and_fallback(active_tag, reason=repr(exc))
        _boot_payload(pm, fallback_tag)


if __name__ == "__main__":
    main()
