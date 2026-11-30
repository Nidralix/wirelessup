import concurrent.futures
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import WirelessUP


class TestWirelessUPServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "From HP"
        self.root.mkdir()
        self.external = Path(self.tmp.name) / "LaptopFiles"
        self.external.mkdir()

        self.token = "test-secret-token-123"
        self.server, self.state = WirelessUP.create_server(
            root_dir=self.root,
            port=0,
            local_token=self.token,
            ui_html_override="<html><script>const T=__LOCAL_TOKEN__;const L=__IS_LOCAL__;</script></html>",
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_get_lan_ips_excludes_apipa(self):
        ips = WirelessUP.get_lan_ips()
        self.assertTrue(len(ips) >= 1)
        for ip in ips:
            self.assertFalse(ip.startswith("169.254."), f"APIPA IP leaked: {ip}")

    def test_http11_keep_alive_head_and_range_download(self):
        sample = self.root / "clip.bin"
        sample.write_bytes(bytes(range(100)))
        empty = self.root / "zero.bin"
        empty.write_bytes(b"")

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            # 1) HEAD request
            conn.request("HEAD", "/api/download?path=clip.bin")
            r1 = conn.getresponse()
            body1 = r1.read()
            self.assertEqual(r1.status, 200)
            self.assertEqual(r1.version, 11)
            self.assertEqual(r1.getheader("Accept-Ranges"), "bytes")
            self.assertEqual(r1.getheader("Content-Length"), "100")
            self.assertEqual(body1, b"")

            # 2) Same TCP connection reused for Range 206
            conn.request("GET", "/api/download?path=clip.bin", headers={"Range": "bytes=10-19"})
            r2 = conn.getresponse()
            body2 = r2.read()
            self.assertEqual(r2.status, 206)
            self.assertEqual(r2.getheader("Content-Range"), "bytes 10-19/100")
            self.assertEqual(body2, bytes(range(10, 20)))

            # 3) Same TCP connection reused for 0-byte empty file
            conn.request("GET", "/api/download?path=zero.bin")
            r3 = conn.getresponse()
            body3 = r3.read()
            self.assertEqual(r3.status, 200)
            self.assertEqual(r3.getheader("Content-Length"), "0")
            self.assertEqual(body3, b"")
        finally:
            conn.close()

    def test_parallel_chunked_upload_end_to_end(self):
        chunk_size = 32 * 1024
        payload = b"ABCD1234" * 20000  # 160,000 bytes (5 chunks)

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(
            "POST",
            "/api/upload/init",
            body=json.dumps({
                "path": "",
                "filename": "big.bin",
                "size": len(payload),
                "last_modified": 123456,
                "chunk_size": chunk_size,
            }),
            headers={"Content-Type": "application/json"},
        )
        init_res = json.loads(conn.getresponse().read())
        conn.close()

        uid = init_res["upload_id"]
        total_chunks = init_res["total_chunks"]
        self.assertEqual(total_chunks, 5)

        def put_chunk(idx: int) -> int:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            start = idx * chunk_size
            data = payload[start : min(len(payload), start + chunk_size)]
            c.request(
                "PUT",
                f"/api/upload/chunk?id={uid}&index={idx}&offset={start}",
                body=data,
                headers={"Content-Type": "application/octet-stream"},
            )
            resp = c.getresponse()
            resp.read()
            c.close()
            return resp.status

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(put_chunk, range(total_chunks)))
        self.assertEqual(statuses, [200] * total_chunks)

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(
            "POST",
            "/api/upload/complete",
            body=json.dumps({"upload_id": uid}),
            headers={"Content-Type": "application/json"},
        )
        comp = conn.getresponse()
        comp_body = json.loads(comp.read())
        conn.close()

        self.assertEqual(comp.status, 200)
        self.assertEqual((self.root / comp_body["saved"]).read_bytes(), payload)

    def test_zero_copy_share_requires_local_token_and_serves_original(self):
        src = self.external / "installer.iso"
        src.write_bytes(b"ISO-CONTENT-999")

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            # Missing token -> 403
            conn.request(
                "POST",
                "/api/share-local",
                body=json.dumps({"paths": [str(src)]}),
                headers={"Content-Type": "application/json"},
            )
            r_forbid = conn.getresponse()
            r_forbid.read()
            self.assertEqual(r_forbid.status, 403)
        finally:
            conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            # Valid token -> 200
            conn.request(
                "POST",
                "/api/share-local",
                body=json.dumps({"paths": [str(src)]}),
                headers={
                    "Content-Type": "application/json",
                    "X-Local-Token": self.token,
                },
            )
            r_ok = conn.getresponse()
            data = json.loads(r_ok.read())
            self.assertEqual(r_ok.status, 200)
            self.assertEqual(len(data["added"]), 1)
            share_url = data["added"][0]["url"]

            # Zero-copy verification: nothing written into root_dir
            self.assertEqual(list(self.root.iterdir()), [])

            # Download shared file directly
            conn.request("GET", share_url)
            r_dl = conn.getresponse()
            self.assertEqual(r_dl.status, 200)
            self.assertEqual(r_dl.read(), b"ISO-CONTENT-999")
        finally:
            conn.close()

    def test_real_ui_html_loads_and_injects_token_only_for_local(self):
        real_server, _ = WirelessUP.create_server(
            root_dir=self.root,
            port=0,
            local_token=self.token,
        )
        t = threading.Thread(target=real_server.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", real_server.server_address[1], timeout=5)
            conn.request("GET", "/")
            resp = conn.getresponse()
            html = resp.read().decode("utf-8")
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertIn("<!DOCTYPE html>", html)
            self.assertIn(self.token, html)
            self.assertIn("const IS_LOCAL = true;", html)
            self.assertIn("EventSource", html)
            self.assertIn("/api/upload/chunk", html)
            self.assertNotIn("ui.html missing", html)
        finally:
            real_server.shutdown()
            real_server.server_close()

    def test_ui_html_never_leaks_token_to_non_local(self):
        # Verify substitution logic directly when client is external
        raw_html = WirelessUP.load_ui_html()
        rendered = (
            raw_html
            .replace("__LOCAL_TOKEN__", json.dumps(""))
            .replace("__IS_LOCAL__", "false")
        )
        self.assertIn('const LOCAL_TOKEN = "";', rendered)
        self.assertIn("const IS_LOCAL = false;", rendered)
        self.assertNotIn(self.token, rendered)

    def test_dual_directory_scopes_and_live_set_dir_with_persistence(self):
        cfg_file = Path(self.tmp.name) / "custom_config.json"
        in_dir = Path(self.tmp.name) / "Incoming"
        out_dir = Path(self.tmp.name) / "SharedOut"
        new_in = Path(self.tmp.name) / "NewIncoming"
        in_dir.mkdir()
        out_dir.mkdir()
        new_in.mkdir()
        (in_dir / "from_phone.txt").write_bytes(b"from-phone")
        (out_dir / "from_laptop.txt").write_bytes(b"from-laptop")

        srv, st = WirelessUP.create_server(
            root_dir=in_dir,
            share_dir=out_dir,
            config_path=cfg_file,
            port=0,
            local_token=self.token,
            ui_html_override="<html></html>",
        )
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            # Check scope=receive vs scope=share listing
            conn.request("GET", "/api/list?scope=receive")
            r_in = json.loads(conn.getresponse().read())
            self.assertEqual([f["name"] for f in r_in["files"]], ["from_phone.txt"])

            conn.request("GET", "/api/list?scope=share")
            r_out = json.loads(conn.getresponse().read())
            self.assertEqual([f["name"] for f in r_out["files"]], ["from_laptop.txt"])

            # Download from share scope
            conn.request("GET", "/api/download?scope=share&path=from_laptop.txt")
            dl = conn.getresponse()
            self.assertEqual(dl.status, 200)
            self.assertEqual(dl.read(), b"from-laptop")

            # set-dir without token -> 403
            conn.request(
                "POST",
                "/api/set-dir",
                body=json.dumps({"target": "receive", "path": str(new_in)}),
                headers={"Content-Type": "application/json"},
            )
            r_403 = conn.getresponse()
            r_403.read()
            self.assertEqual(r_403.status, 403)
            conn.close()

            # set-dir with token -> 200 and persisted
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            conn.request(
                "POST",
                "/api/set-dir",
                body=json.dumps({"target": "receive", "path": str(new_in)}),
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r_ok = conn.getresponse()
            body = json.loads(r_ok.read())
            self.assertEqual(r_ok.status, 200)
            self.assertEqual(body["receive_dir"], str(new_in.resolve()))
            self.assertEqual(st.receive_dir, new_in.resolve())
            saved_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(saved_cfg["receive_dir"], str(new_in.resolve()))

            # Invalid non-existent path -> 400
            conn.request(
                "POST",
                "/api/set-dir",
                body=json.dumps({"target": "share", "path": str(Path(self.tmp.name) / "nope")}),
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r_bad = conn.getresponse()
            r_bad.read()
            self.assertEqual(r_bad.status, 400)
            conn.close()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_picker_cmd_supports_script_and_frozen_modes(self):
        cmd_script = WirelessUP._picker_cmd("--_pick-dir", r"C:\Temp", frozen=False)
        self.assertEqual(cmd_script[0], sys.executable)
        self.assertTrue(cmd_script[1].endswith("WirelessUP.py"))
        self.assertEqual(cmd_script[2:], ["--_pick-dir", r"C:\Temp"])

        cmd_frozen = WirelessUP._picker_cmd("--_pick-dir", r"C:\Temp", frozen=True)
        self.assertEqual(cmd_frozen, [sys.executable, "--_pick-dir", r"C:\Temp"])

    def test_ui_html_has_watermark_dual_folder_controls_and_no_ai_slop(self):
        html = WirelessUP.load_ui_html()
        # Required features & watermark
        self.assertIn("-Lana Auburnwood", html)
        self.assertIn("/api/pick-dir", html)
        self.assertIn('IS_LOCAL ? "receive" : "share"', html)
        self.assertIn("/api/list?scope=", html)
        self.assertIn("/api/download?scope=", html)
        self.assertIn("config_changed", html)
        # Anti-slop invariants: no neon magenta accent, no emoji header clutter
        self.assertNotIn("#ec4899", html.lower())
        for slop_emoji in ("📡", "🚀", "📥", "📤", "📂", "📦", "⚠️", "👉", "🏠"):
            self.assertNotIn(slop_emoji, html, f"AI slop emoji found in ui.html: {slop_emoji}")


if __name__ == "__main__":
    unittest.main()
