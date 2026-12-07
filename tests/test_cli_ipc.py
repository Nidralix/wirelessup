import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import WirelessUP


class TestCliIpcHandoff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "From HP"
        self.root.mkdir()
        self.state_file = Path(self.tmp.name) / "wirelessup.json"
        self.sample = Path(self.tmp.name) / "archive.zip"
        self.sample.write_bytes(b"PK-ZIP-TEST")

    def tearDown(self):
        self.tmp.cleanup()

    def test_handoff_returns_false_when_no_server_running(self):
        self.assertFalse(
            WirelessUP.try_handoff_to_running_server([self.sample], self.state_file)
        )
        # Dead port in state file also returns False cleanly
        WirelessUP.write_state_file(self.state_file, port=59999, token="dead")
        self.assertFalse(
            WirelessUP.try_handoff_to_running_server([self.sample], self.state_file)
        )

    def test_handoff_pushes_paths_to_running_server_zero_copy(self):
        token = "live-session-token"
        server, _ = WirelessUP.create_server(
            self.root,
            config_path=Path(self.tmp.name) / "ipc_cfg.json",
            port=0,
            local_token=token,
        )
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            WirelessUP.write_state_file(self.state_file, port=port, token=token)
            ok = WirelessUP.try_handoff_to_running_server([self.sample], self.state_file)
            self.assertTrue(ok)

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/inbox")
            data = json.loads(conn.getresponse().read())
            conn.close()
            self.assertEqual(len(data["items"]), 1)
            self.assertEqual(data["items"][0]["name"], "archive.zip")
            self.assertEqual(list(self.root.iterdir()), [])
        finally:
            server.shutdown()
            server.server_close()

    def test_portable_files_have_no_hardcoded_machine_paths_or_forced_dir_override(self):
        app_dir = Path(__file__).resolve().parents[1]
        runtime_files = [
            "launcher.py",
            "patcher.py",
            "splash_win.py",
            "WirelessUP.py",
            "transfer.py",
            "qr_svg.py",
            "discovery.py",
            "win_native.py",
            "updater.py",
            "usb_bridge.py",
            "drop_ring.py",
            "drop_ring_gfx.py",
            "tray_win.py",
            "ui.html",
            "Start-WirelessUP.bat",
            "Start-WirelessUP-Tray.vbs",
            "Send-To-HP.bat",
            "Build-Portable-EXE.bat",
            "Build-Release.ps1",
            "README.md",
        ]
        for rel in runtime_files:
            p = app_dir / rel
            self.assertTrue(p.is_file(), f"Missing portable file: {rel}")
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("C:\\Users\\ASUS", text, f"Hardcoded user path in {rel}")
            self.assertNotIn("D:\\vs_project", text, f"Hardcoded workspace path in {rel}")

        start_bat = (app_dir / "Start-WirelessUP.bat").read_text(encoding="utf-8")
        # Must not force -d override so config.json receive_dir persists across restarts
        self.assertNotIn(" -d ", start_bat)
        # Must fallback beyond py-only for laptops without py launcher
        self.assertIn("python", start_bat.lower())
        build_bat = (app_dir / "Build-Portable-EXE.bat").read_text(encoding="utf-8")
        self.assertIn("--noconsole", build_bat)


if __name__ == "__main__":
    unittest.main()
