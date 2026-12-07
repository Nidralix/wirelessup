import hashlib
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
