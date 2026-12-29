import os
import subprocess
import unittest
from pathlib import Path


class TestAndroidApkBuild(unittest.TestCase):
    def test_build_and_verify_signed_android_10_11_12_compatible_apk(self):
        root = Path(__file__).resolve().parents[1]
        script = root / "android-app" / "build-apk.ps1"
        apk = root / "dist" / "WirelessUP-Android.apk"
        sdk = Path(os.environ.get("ANDROID_HOME", r"D:\Android"))
        aapt2 = sdk / "build-tools" / "34.0.0" / "aapt2.exe"

        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"APK build failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertTrue(apk.is_file() and apk.stat().st_size > 5000)

        badging = subprocess.run(
            [str(aapt2), "dump", "badging", str(apk)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn("package: name='com.lana.wirelessup'", badging)
        self.assertIn("versionCode='11'", badging)
        self.assertIn("versionName='7.0.1'", badging)
        self.assertIn("sdkVersion:'26'", badging)
        self.assertIn("targetSdkVersion:'34'", badging)
        self.assertIn("android.permission.WAKE_LOCK", badging)
        self.assertIn("android.permission.FOREGROUND_SERVICE_DATA_SYNC", badging)
        self.assertIn("android.permission.SYSTEM_ALERT_WINDOW", badging)
        self.assertIn("android.permission.REQUEST_INSTALL_PACKAGES", badging)

        import zipfile
        zipalign = sdk / "build-tools" / "34.0.0" / "zipalign.exe"
        za = subprocess.run(
            [str(zipalign), "-c", "-v", "4", str(apk)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn("Verification succesful", za)
        entry_lines = [ln for ln in za.splitlines() if ln.startswith(" ")]
        self.assertTrue(entry_lines, f"No entry lines parsed from zipalign output:\n{za}")
        for ln in entry_lines:
            self.assertNotIn("\\", ln, f"Windows backslash found in raw APK entry line: {ln}")

        with zipfile.ZipFile(apk, "r") as zf:
            names = zf.namelist()
            self.assertIn("classes.dex", names)
            for name in names:
                self.assertNotIn("\\", name, f"Backslash in APK zip entry: {name}")
                self.assertFalse(name.startswith("assets/"), f"Unexpected WebView asset bundled: {name}")
            dex = zf.read("classes.dex")
            for required in (b"TransferLocks", b"SpotlightTourOverlay", b"tryParallelRangeDownload"):
                self.assertIn(required, dex, f"Missing expected symbol in classes.dex: {required!r}")
            for forbidden in (
                b"Landroid/webkit/WebView;",
                b"AndroidBridge",
                b"AndroidPatchManager",
                b"appassets.wirelessup.local",
                b"appassets.androidplatform.net",
            ):
                self.assertNotIn(forbidden, dex, f"Forbidden WebView symbol leaked into classes.dex: {forbidden!r}")


if __name__ == "__main__":
    unittest.main()
