import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import patcher


class TestPatcher(unittest.TestCase):
    def _make_source_tree(self, root: Path, version_tag: str = "7.0.1", ui_marker: str = "PATCHED-UI") -> None:
        for fname in patcher.PAYLOAD_FILES:
            p = root / fname
            if fname == "ui.html":
                p.write_text(f"<html><body>{ui_marker} {version_tag}</body></html>", encoding="utf-8")
            else:
                p.write_text(f"# {fname} {version_tag}\nVERSION = '{version_tag}'\n", encoding="utf-8")

    def test_stage_promote_verify_rollback_and_max3_retention(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "src"
            src.mkdir()
            patches_dir = base / "patches"
            pm = patcher.PatchManager(patches_dir, shell_major=7, max_keep=3)

            # Build and stage 4 versions sequentially -> prunes oldest to keep max 3
            for minor in (1, 2, 3, 4):
                ver = f"7.0.{minor}"
                tag = f"v{ver}"
                self._make_source_tree(src, ver, f"UI-v{ver}")
                out_zip = base / f"pc-patch-{tag}.zip"
                info = patcher.build_pc_patch_zip(src, out_zip, version=ver, release_type="small", min_shell_major=7)
                raw = out_zip.read_bytes()
                staged_dir = pm.stage_patch_bytes(tag, raw, expected_sha256=info["sha256"])
                self.assertTrue((staged_dir / "ui.html").is_file())
                self.assertEqual(pm.get_pending_tag(), tag)

                # Zero-wait boot promotion moves pending -> active (<10ms local)
                promoted = pm.promote_pending()
                self.assertEqual(promoted, tag)
                self.assertEqual(pm.get_pending_tag(), "")
                st = pm.get_active_state()
                self.assertEqual(st["active_tag"], tag)
                self.assertTrue(st["pending_verify"])
                pm.confirm_boot_healthy(tag)
                self.assertFalse(pm.get_active_state()["pending_verify"])

            # Retention cap: max 3 newest versions kept on disk
            installed_tags = [p["tag"] for p in pm.list_installed_patches()]
            self.assertEqual(installed_tags, ["v7.0.4", "v7.0.3", "v7.0.2"])
            self.assertFalse((patches_dir / "v7.0.1").exists())

            # Instant rollback pointer switch to v7.0.3
            pm.switch_active_patch("v7.0.3")
            self.assertEqual(pm.get_active_state()["active_tag"], "v7.0.3")
            self.assertIn("UI-v7.0.3", (pm.get_active_dir() / "ui.html").read_text(encoding="utf-8"))

            # Broken patch quarantine & automatic fallback to previous_tag
            pm.switch_active_patch("v7.0.4")
            fallback = pm.mark_broken_and_fallback("v7.0.4", "ImportError: simulated crash")
            self.assertEqual(fallback, "v7.0.3")
            self.assertTrue(pm.is_broken("v7.0.4"))
            self.assertEqual(pm.get_active_state()["active_tag"], "v7.0.3")
            self.assertNotIn("v7.0.4", [p["tag"] for p in pm.list_installed_patches()])

    def test_rejects_zip_slip_bad_sha256_and_incompatible_shell_major(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pm = patcher.PatchManager(base / "patches", shell_major=7)

            # 1) Zip-Slip traversal rejected
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("../../evil.py", "print('pwn')")
            with self.assertRaises(ValueError):
                pm.stage_patch_bytes("v7.0.9", buf.getvalue())
            self.assertFalse((base / "evil.py").exists())

            # 2) Bad SHA-256 rejected
            src = base / "src"
            src.mkdir()
            self._make_source_tree(src, "7.0.5")
            out_zip = base / "pc-patch-v7.0.5.zip"
            patcher.build_pc_patch_zip(src, out_zip, version="7.0.5", min_shell_major=7)
            with self.assertRaises(ValueError):
                pm.stage_patch_bytes("v7.0.5", out_zip.read_bytes(), expected_sha256="0" * 64)

            # 3) Higher min_shell_major rejected
            out_zip_v8 = base / "pc-patch-v8.0.1.zip"
            info8 = patcher.build_pc_patch_zip(src, out_zip_v8, version="8.0.1", min_shell_major=8)
            with self.assertRaises(ValueError):
                pm.stage_patch_bytes("v8.0.1", out_zip_v8.read_bytes(), expected_sha256=info8["sha256"])

    def test_build_android_patch_zip_packs_ui_bundle_and_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ui_dir = base / "ui"
            ui_dir.mkdir()
            (ui_dir / "index.html").write_text("<!DOCTYPE html><html>Android UI</html>", encoding="utf-8")
            out_zip = base / "android-patch-v7.0.1.zip"
            info = patcher.build_android_patch_zip(ui_dir, out_zip, version="7.0.1", min_shell_major=7)
            self.assertTrue(out_zip.is_file())
            self.assertEqual(len(info["sha256"]), 64)
            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("manifest.json", names)
                self.assertIn("index.html", names)
                mf = json.loads(zf.read("manifest.json").decode("utf-8"))
                self.assertEqual(mf["version"], "7.0.1")
                self.assertEqual(mf["min_shell_major"], 7)


if __name__ == "__main__":
    unittest.main()
