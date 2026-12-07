import hashlib
import socket
import ssl
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import updater


class TestUpdater(unittest.TestCase):
    def test_parse_version_and_stable_filter_and_3_version_cache_pruning(self):
        self.assertEqual(updater.parse_version("v5.0.0"), (5, 0, 0))
        self.assertGreater(updater.parse_version("v5.1.0"), updater.parse_version("4.2.0"))

        raw_releases = [
            {"tag_name": "v5.2.0-beta.1", "draft": False, "prerelease": True, "body": "", "published_at": "2026-12-08", "assets": []},
            {"tag_name": "v5.1.0", "draft": False, "prerelease": False, "body": "Fixes", "published_at": "2026-12-07", "assets": [
                {"name": "WirelessUP.exe", "size": 1000, "browser_download_url": "https://example.test/51.exe"},
                {"name": "WirelessUP-Android.apk", "size": 500, "browser_download_url": "https://example.test/51.apk"},
            ]},
            {"tag_name": "v4.2.0", "draft": False, "prerelease": False, "body": "Older", "published_at": "2026-12-06", "assets": [
                {"name": "WirelessUP.exe", "size": 900, "browser_download_url": "https://example.test/42.exe"},
            ]},
            {"tag_name": "v5.3.0-draft", "draft": True, "prerelease": False, "body": "", "published_at": "2026-12-09", "assets": []},
        ]
        with tempfile.TemporaryDirectory() as td:
            vm = updater.VersionManager("5.0.0", Path(td))
            with mock.patch.object(vm, "_http_get_json", return_value=raw_releases):
                rels = vm.fetch_releases()
            self.assertEqual([r["tag"] for r in rels], ["v5.1.0", "v4.2.0"])
            st = vm.get_status(skipped_version="")
            self.assertTrue(st["update_available"])
            self.assertEqual(st["latest_tag"], "v5.1.0")
            # Stay / skip suppresses update_available badge
            st_skip = vm.get_status(skipped_version="v5.1.0")
            self.assertFalse(st_skip["update_available"])

            # 3-version local EXE cache keeps newest 3 only
            for tag in ("v4.0.0", "v4.1.0", "v4.2.0", "v5.0.0"):
                p = Path(td) / f"WirelessUP-{tag}.exe"
                p.write_bytes(b"MZ" + b"\x00" * 64)
            vm.prune_exe_cache(keep=3)
            cached = [c["tag"] for c in vm.list_cached_exes()]
            self.assertEqual(cached, ["v5.0.0", "v4.2.0", "v4.1.0"])

    def test_extract_expected_sha256_and_magic_validation(self):
        payload = b"MZ" + b"TESTEXE" * 8
        digest = hashlib.sha256(payload).hexdigest()
        body = f"Release notes\n{digest}  WirelessUP.exe\n"
        self.assertEqual(updater.extract_expected_sha256(body, "WirelessUP.exe"), digest)
        self.assertEqual(updater.extract_expected_sha256("no hashes here", "WirelessUP.exe"), "")
        self.assertTrue(updater.verify_binary_bytes(payload, "exe", digest))
        self.assertFalse(updater.verify_binary_bytes(b"NOT_PE", "exe", ""))
        self.assertFalse(updater.verify_binary_bytes(payload, "exe", "0" * 64))
        self.assertTrue(updater.verify_binary_bytes(b"PK\x03\x04dummy", "apk", ""))

    def test_major_vs_small_update_classification_and_tour_trigger_rules(self):
        # Explicit metadata overrides SemVer heuristic
        self.assertEqual(updater.extract_release_type("Notes\nrelease_type: major\n"), "major")
        self.assertEqual(updater.extract_release_type("release_type: small"), "small")
        self.assertEqual(updater.extract_release_type("just bugfixes"), "")

        self.assertEqual(updater.classify_update_type("5.0.0", "6.0.0", ""), "major")
        self.assertEqual(updater.classify_update_type("5.0.0", "5.1.0", ""), "small")
        self.assertEqual(updater.classify_update_type("5.0.0", "5.0.1", ""), "small")
        self.assertEqual(updater.classify_update_type("5.0.0", "5.1.0", "release_type: major"), "major")

        # Rule 1: First install (last_tour_major_version == 0) -> onboarding
        self.assertEqual(updater.determine_tour_trigger("5.1.0", 0, "small", ""), "onboarding")
        # Rule 2: Major version increase (4 -> 5) -> major_update
        self.assertEqual(updater.determine_tour_trigger("5.0.0", 4, "auto", "v4.2.0"), "major_update")
        # Rule 2b: Explicit release_type="major" for unseen tag -> major_update, then none once seen
        self.assertEqual(updater.determine_tour_trigger("5.1.0", 5, "major", "v5.0.0"), "major_update")
        self.assertEqual(updater.determine_tour_trigger("5.1.0", 5, "major", "v5.1.0"), "none")
        # Rule 3: Small update (MINOR/PATCH bump with same major) -> strictly none
        self.assertEqual(updater.determine_tour_trigger("5.1.0", 5, "small", "v5.0.0"), "none")
        self.assertEqual(updater.determine_tour_trigger("5.0.2", 5, "auto", "v5.0.0"), "none")
        # v6.0.0 Major Update from 5.x -> major_update; v6.0.1 Small Update -> strictly none
        self.assertEqual(updater.determine_tour_trigger("6.0.0", 5, "major", "v5.1.0"), "major_update")
        self.assertEqual(updater.determine_tour_trigger("6.0.1", 6, "small", "v6.0.0"), "none")

    def test_error_classification_etag_304_and_transient_retry(self):
        # 1) Human-readable error classification (zero raw urlopen/gaierror leaks)
        cases = [
            (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "offline_dns"),
            (urllib.error.URLError(TimeoutError("timed out")), "timeout_reset"),
            (ConnectionResetError(10054, "forcibly closed"), "timeout_reset"),
            (urllib.error.HTTPError("https://api.github.com", 403, "rate limit exceeded", {}, None), "rate_limit"),
            (urllib.error.HTTPError("https://api.github.com", 429, "Too Many Requests", {}, None), "rate_limit"),
            (urllib.error.URLError(ssl.SSLError("CERTIFICATE_VERIFY_FAILED")), "ssl_captive"),
            (RuntimeError("unexpected socket fail"), "network_error"),
        ]
        for exc, expected_code in cases:
            code, msg = updater.classify_fetch_error(exc)
            self.assertEqual(code, expected_code, f"Wrong code for {exc!r}")
            self.assertTrue(len(msg) > 10)
            for raw_leak in ("urlopen", "11001", "getaddrinfo", "Traceback"):
                self.assertNotIn(raw_leak.lower(), msg.lower())

        # 2) 1x automatic retry recovers from transient DNS failure
        raw_rel = [{
            "tag_name": "v6.0.0", "draft": False, "prerelease": False,
            "body": "release_type: major", "published_at": "2026-12-07",
            "assets": [{"name": "WirelessUP.exe", "size": 1000, "browser_download_url": "https://example.test/60.exe"}],
        }]
        with tempfile.TemporaryDirectory() as td:
            vm = updater.VersionManager("5.1.0", Path(td))
            calls = {"n": 0}

            def flaky_get(url, timeout=8.0, etag=""):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
                vm._etag = '"etag-v6"'
                return raw_rel

            with mock.patch.object(vm, "_http_get_json", side_effect=flaky_get):
                rels = vm.fetch_releases(retry_delay=0.0)
            self.assertEqual(calls["n"], 2)
            self.assertEqual([r["tag"] for r in rels], ["v6.0.0"])
            self.assertEqual(vm.get_status()["last_error_code"], "")

            # 3) Subsequent fetch sends ETag and handles 304 (None) cleanly without clearing releases
            seen_etags = []

            def not_modified(url, timeout=8.0, etag=""):
                seen_etags.append(etag)
                return None

            with mock.patch.object(vm, "_http_get_json", side_effect=not_modified):
                rels_304 = vm.fetch_releases(retry_delay=0.0)
            self.assertEqual(seen_etags, ['"etag-v6"'])
            self.assertEqual([r["tag"] for r in rels_304], ["v6.0.0"])
            st = vm.get_status()
            self.assertTrue(st["etag_cached"])
            self.assertEqual(st["last_error_code"], "")

            # 4) Persistent failure sets structured error code & respects silent flag
            with mock.patch.object(
                vm, "_http_get_json", side_effect=urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
            ):
                vm.fetch_releases(silent=True, retry_delay=0.0)
            st_err = vm.get_status()
            self.assertEqual(st_err["last_error_code"], "offline_dns")
            self.assertTrue(st_err["last_check_silent"])
            self.assertNotIn("11001", st_err["last_error"])

    def test_spawn_windows_swap_uses_zero_cmd_finish_swap_and_sanitizes_env(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "WirelessUP-v7.0.0.exe"
            dst = Path(td) / "WirelessUP.exe"
            src.write_bytes(b"MZNEW")
            dst.write_bytes(b"MZOLD")

            captured = {}

            def fake_popen(cmd, **kwargs):
                captured["cmd"] = cmd
                captured["kwargs"] = kwargs
                return mock.Mock()

            fake_env = {
                "PATH": r"C:\Windows\System32;C:\Users\X\AppData\Local\Temp\_MEI12345;C:\Tools",
                "_PYI_ARCHIVE_FILE": r"D:\old\WirelessUP.exe",
                "_PYI_APPLICATION_HOME_DIR": r"C:\Users\X\AppData\Local\Temp\_MEI12345",
                "_MEIPASS2": r"C:\Users\X\AppData\Local\Temp\_MEI12345",
                "PYTHONHOME": r"C:\Users\X\AppData\Local\Temp\_MEI12345",
                "PYTHONPATH": r"C:\Users\X\AppData\Local\Temp\_MEI12345",
                "TCL_LIBRARY": r"C:\Users\X\AppData\Local\Temp\_MEI12345\tcl",
                "TK_LIBRARY": r"C:\Users\X\AppData\Local\Temp\_MEI12345\tk",
                "SYSTEMROOT": r"C:\Windows",
            }
            with mock.patch.object(updater.sys, "platform", "win32"), \
                 mock.patch.object(updater.os, "environ", fake_env), \
                 mock.patch.object(updater.subprocess, "Popen", side_effect=fake_popen):
                ok = updater.VersionManager.spawn_windows_swap(src, dst, 24700, ["--tray", "--silent"])

            self.assertTrue(ok)
            cmd = captured["cmd"]
            # Must launch new_exe directly with --_finish-swap (ZERO cmd.exe, ZERO .cmd file, ZERO find)
            self.assertEqual(cmd[0], str(src.resolve()))
            self.assertEqual(cmd[1], "--_finish-swap")
            self.assertEqual(cmd[2], str(dst.resolve()))
            self.assertEqual(cmd[3], "24700")
            self.assertEqual(cmd[4:], ["--tray", "--silent"])
            self.assertFalse(any("cmd.exe" in str(c).lower() or str(c).lower().endswith(".cmd") for c in cmd))

            # Must NOT use DETACHED_PROCESS (0x00000008); uses CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
            flags = captured["kwargs"]["creationflags"]
            self.assertEqual(flags & 0x00000008, 0)
            self.assertTrue(flags & 0x08000000)

            # Must set PYINSTALLER_RESET_ENVIRONMENT=1 and strip all PyInstaller/_MEI/Python env vars
            env = captured["kwargs"]["env"]
            self.assertEqual(env.get("PYINSTALLER_RESET_ENVIRONMENT"), "1")
            for bad_k in ("_PYI_ARCHIVE_FILE", "_PYI_APPLICATION_HOME_DIR", "_MEIPASS2", "PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY"):
                self.assertNotIn(bad_k, env)
            self.assertNotIn("_MEI12345", env.get("PATH", ""))
            self.assertIn(r"C:\Windows\System32", env.get("PATH", ""))
            self.assertIn(r"C:\Tools", env.get("PATH", ""))
            self.assertEqual(env.get("SYSTEMROOT"), r"C:\Windows")

    def test_fetch_releases_parses_pc_android_patches_and_urgent_flag(self):
        self.assertTrue(updater.extract_urgent_flag("release_type: small\nurgent: true\n"))
        self.assertFalse(updater.extract_urgent_flag("release_type: small\nnormal notes"))
        raw = [{
            "tag_name": "v7.0.1", "draft": False, "prerelease": False,
            "body": "release_type: small\nurgent: true\n" + ("a" * 64) + "  pc-patch-v7.0.1.zip\n" + ("b" * 64) + "  android-patch-v7.0.1.zip\n",
            "published_at": "2026-12-07",
            "assets": [
                {"name": "pc-patch-v7.0.1.zip", "size": 61200, "browser_download_url": "https://example.test/pc-patch.zip"},
                {"name": "android-patch-v7.0.1.zip", "size": 34500, "browser_download_url": "https://example.test/android-patch.zip"},
                {"name": "WirelessUP.exe", "size": 11000000, "browser_download_url": "https://example.test/app.exe"},
                {"name": "WirelessUP-Android.apk", "size": 170000, "browser_download_url": "https://example.test/app.apk"},
            ],
        }]
        with tempfile.TemporaryDirectory() as td:
            vm = updater.VersionManager("7.0.0", Path(td))
            with mock.patch.object(vm, "_http_get_json", return_value=raw):
                rels = vm.fetch_releases(retry_delay=0.0)
            self.assertEqual(len(rels), 1)
            r = rels[0]
            self.assertTrue(r["urgent"])
            self.assertEqual(r["pc_patch"]["name"], "pc-patch-v7.0.1.zip")
            self.assertEqual(r["pc_patch"]["sha256"], "a" * 64)
            self.assertEqual(r["android_patch"]["name"], "android-patch-v7.0.1.zip")
            self.assertEqual(r["android_patch"]["sha256"], "b" * 64)


if __name__ == "__main__":
    unittest.main()
