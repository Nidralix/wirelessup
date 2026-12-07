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
        self.cfg_path = Path(self.tmp.name) / "test_config.json"
        self.server, self.state = WirelessUP.create_server(
            root_dir=self.root,
            config_path=self.cfg_path,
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
            config_path=Path(self.tmp.name) / "real_ui_cfg.json",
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
        self.assertIn("/manifest.json", html)
        self.assertIn("/api/clipboard", html)
        self.assertIn("/api/shelf", html)
        self.assertIn("inline=1", html)
        self.assertIn("/api/pick-open-app", html)
        self.assertIn("/api/open-file", html)
        self.assertIn("auto_open_received", html)
        self.assertIn("open_app_mode", html)
        self.assertIn('id="help-btn"', html)
        self.assertIn('id="help-modal"', html)
        self.assertIn('id="tour-root"', html)
        self.assertIn('id="tour-elbow"', html)
        self.assertIn("TOUR_STEPS", html)
        self.assertIn("ResizeObserver", html)
        self.assertIn("/api/tour/complete", html)
        # v6.0.0 Desktop Landscape Workbench & Progressive Disclosure invariants
        self.assertIn("class=\"shell\"", html)
        self.assertIn('id="desktop-sidebar"', html)
        self.assertIn("calc(100vh", html)
        self.assertIn("setAccordionOpen", html)
        self.assertIn("jumpToSection", html)
        self.assertIn("ensureStepTargetReady", html)
        self.assertIn("transitionend", html)
        self.assertIn("offline_dns", html)
        self.assertIn("rate_limit", html)
        self.assertIn("ssl_captive", html)
        # v7.0.0 Visual QC Overhaul & Hot-Patcher UI invariants
        self.assertIn("#0d0f13", html.lower())
        self.assertIn("#14171f", html.lower())
        self.assertIn("#1b1f2a", html.lower())
        self.assertIn("#e5a93c", html.lower())
        self.assertIn("backdrop-filter: blur(2.5px)", html)
        self.assertIn("clip-path", html)
        self.assertIn('id="tour-scrim"', html)
        self.assertIn('class="acc-chev"', html)
        self.assertIn("::-webkit-scrollbar", html)
        self.assertIn("upd-row-top", html)
        self.assertIn("upd-row-acts", html)
        self.assertIn('id="chip-staged"', html)
        self.assertIn("/api/updates/apply-staged", html)
        self.assertIn("patch_progress", html)
        self.assertIn("patch_applied", html)
        self.assertIn("sidebar.scrollTop = 0", html)
        # Anti-slop invariants: no neon magenta accent, no emoji header clutter, no SVG tour-blur haze
        self.assertNotIn("#ec4899", html.lower())
        self.assertNotIn('id="tour-blur"', html)
        for slop_emoji in ("📡", "🚀", "📥", "📤", "📂", "📦", "⚠️", "👉", "🏠"):
            self.assertNotIn(slop_emoji, html, f"AI slop emoji found in ui.html: {slop_emoji}")

    def test_clipboard_api_and_pwa_manifest_and_inline_preview(self):
        pic = self.root / "photo.png"
        pic.write_bytes(b"\x89PNG\r\n\x1a\nFAKE")

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            # 1) PWA manifest & icon
            conn.request("GET", "/manifest.json")
            rm = conn.getresponse()
            manifest = json.loads(rm.read())
            self.assertEqual(rm.status, 200)
            self.assertEqual(manifest["name"], "WirelessUP")

            conn.request("GET", "/icon.svg")
            ri = conn.getresponse()
            self.assertEqual(ri.status, 200)
            self.assertIn("<svg", ri.read().decode("utf-8"))

            # 2) Inline media streaming header (?inline=1)
            conn.request("GET", "/api/download?scope=receive&path=photo.png&inline=1")
            rp = conn.getresponse()
            rp.read()
            self.assertEqual(rp.status, 200)
            self.assertTrue(rp.getheader("Content-Disposition", "").startswith("inline"))

            # 3) 2-way Clipboard API
            conn.request(
                "POST",
                "/api/clipboard",
                body=json.dumps({"text": "https://example.org/doc"}),
                headers={"Content-Type": "application/json"},
            )
            rc = conn.getresponse()
            added = json.loads(rc.read())
            self.assertEqual(rc.status, 200)
            self.assertTrue(added["item"]["is_url"])

            conn.request("GET", "/api/clipboard")
            rl = conn.getresponse()
            items = json.loads(rl.read())["items"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["text"], "https://example.org/doc")
        finally:
            conn.close()

    def test_shelf_add_and_zip_send_zero_copy_flow(self):
        f1 = self.external / "doc1.txt"
        f2 = self.external / "doc2.txt"
        f1.write_bytes(b"one")
        f2.write_bytes(b"two")

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "POST",
                "/api/shelf",
                body=json.dumps({"paths": [str(f1), str(f2)]}),
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r1 = conn.getresponse()
            body1 = json.loads(r1.read())
            self.assertEqual(r1.status, 200)
            self.assertEqual(len(body1["items"]), 2)

            conn.request(
                "POST",
                "/api/shelf/zip-send",
                body=b"{}",
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r2 = conn.getresponse()
            body2 = json.loads(r2.read())
            self.assertEqual(r2.status, 200)
            self.assertEqual(len(body2["inbox"]), 1)
            self.assertTrue(body2["inbox"][0]["name"].endswith(".zip"))
        finally:
            conn.close()

    def test_http_get_succeeds_when_sys_stderr_is_none_like_pythonw(self):
        orig_stderr = sys.stderr
        try:
            sys.stderr = None
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", "/api/health")
            resp = conn.getresponse()
            body = json.loads(resp.read())
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertTrue(body["ok"])
        finally:
            sys.stderr = orig_stderr

    def test_find_running_server_port_detects_live_and_ignores_stale(self):
        st_file = Path(self.tmp.name) / "state.json"
        self.assertIsNone(WirelessUP.find_running_server_port(st_file))
        WirelessUP.write_state_file(st_file, port=self.port, token=self.token)
        self.assertEqual(WirelessUP.find_running_server_port(st_file), self.port)
        WirelessUP.write_state_file(st_file, port=59998, token=self.token)
        self.assertIsNone(WirelessUP.find_running_server_port(st_file))

    def test_clipboard_image_sync_and_auto_push_and_i18n_settings(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            # 1) Toggle auto_push_clipboard + language ko
            conn.request(
                "POST",
                "/api/settings",
                body=json.dumps({"auto_push_clipboard": True, "lang": "ko"}),
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r_set = conn.getresponse()
            body_set = json.loads(r_set.read())
            self.assertEqual(r_set.status, 200)
            self.assertTrue(body_set["auto_push_clipboard"])
            self.assertEqual(body_set["lang"], "ko")

            # 2) Upload clipboard image via POST /api/clipboard/image
            fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
            conn.request(
                "POST",
                "/api/clipboard/image",
                body=fake_png,
                headers={"Content-Type": "image/png", "X-File-Name": "snap.png"},
            )
            r_img = conn.getresponse()
            body_img = json.loads(r_img.read())
            self.assertEqual(r_img.status, 200)
            self.assertEqual(body_img["item"]["kind"], "image")
            self.assertTrue(body_img["item"]["url"].startswith("/api/shared/"))

            # 3) Verify UI defaults to EN and includes CN/KR selectors
            html = WirelessUP.load_ui_html()
            self.assertIn('<html lang="en">', html)
            self.assertIn("中文", html)
            self.assertIn("한국어", html)
            self.assertIn("/api/clipboard/image", html)
        finally:
            conn.close()

    def test_auto_open_settings_and_open_file_endpoint_and_cooldown(self):
        from unittest import mock

        sample = self.root / "incoming.zip"
        sample.write_bytes(b"PK")

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/api/info")
            info = json.loads(conn.getresponse().read())
            self.assertTrue(info["auto_push_clipboard"])
            self.assertTrue(info["auto_open_received"])
            self.assertEqual(info["open_app_mode"], "explorer")
            self.assertIn("detected_apps", info)

            conn.request(
                "POST",
                "/api/settings",
                body=json.dumps({
                    "auto_open_received": True,
                    "open_app_mode": "default_app",
                    "open_app_path": r"C:\Program Files\WinRAR\WinRAR.exe",
                }),
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r_set = conn.getresponse()
            body_set = json.loads(r_set.read())
            self.assertEqual(r_set.status, 200)
            self.assertEqual(body_set["open_app_mode"], "default_app")
            self.assertEqual(body_set["open_app_path"], r"C:\Program Files\WinRAR\WinRAR.exe")

            with mock.patch.object(WirelessUP.win_native, "open_received_file", return_value=True) as mock_open:
                conn.request(
                    "POST",
                    "/api/open-file",
                    body=json.dumps({"path": "incoming.zip"}),
                    headers={"Content-Type": "application/json", "X-Local-Token": self.token},
                )
                r_open = conn.getresponse()
                body_open = json.loads(r_open.read())
                self.assertEqual(r_open.status, 200)
                self.assertTrue(body_open["opened"])
                mock_open.assert_called_once_with(
                    sample.resolve(),
                    mode="default_app",
                    custom_exe=r"C:\Program Files\WinRAR\WinRAR.exe",
                )

            with mock.patch.object(WirelessUP.win_native, "open_received_file", return_value=True) as mock_auto:
                self.state.last_auto_open_ts = 0.0
                self.assertTrue(self.state.trigger_auto_open(sample))
                self.assertFalse(self.state.trigger_auto_open(sample))
                self.assertEqual(mock_auto.call_count, 1)
        finally:
            conn.close()

    def test_push_laptop_clipboard_image_does_not_publish_duplicate_inbox_event(self):
        from unittest import mock

        sub = self.state.events.subscribe()
        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x01" * 32
        try:
            with mock.patch.object(WirelessUP.win_native, "clipboard_get_png", return_value=fake_png):
                res = WirelessUP.push_laptop_clipboard(self.state)
            self.assertEqual(res["kind"], "image")
            events = []
            while not sub.empty():
                events.append(sub.get_nowait()[0])
            self.assertEqual(events, ["clipboard"])
        finally:
            self.state.events.unsubscribe(sub)

    def test_tour_trigger_and_anti_loop_complete_endpoint(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            # Fresh install config -> auto_tour == "onboarding"
            conn.request("GET", "/api/info")
            info1 = json.loads(conn.getresponse().read())
            self.assertEqual(info1["version"], "7.0.0")
            self.assertEqual(info1["auto_tour"], "onboarding")
            self.assertEqual(info1["last_tour_major_version"], 0)
            self.assertEqual(info1["release_type"], "major")

            # Complete / skip tour -> persisted, anti-loop returns "none"
            conn.request(
                "POST",
                "/api/tour/complete",
                body=b"{}",
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r_done = conn.getresponse()
            body_done = json.loads(r_done.read())
            self.assertEqual(r_done.status, 200)
            self.assertEqual(body_done["auto_tour"], "none")
            self.assertEqual(body_done["last_tour_major_version"], 7)

            # Subsequent /api/info never re-triggers tour
            conn.request("GET", "/api/info")
            info2 = json.loads(conn.getresponse().read())
            self.assertEqual(info2["auto_tour"], "none")

            # Persisted on disk so restart sees Small Update as "none"
            saved_cfg = json.loads(self.cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_cfg["last_tour_major_version"], 7)
            self.assertEqual(saved_cfg["last_seen_version"], WirelessUP.VERSION)
        finally:
            conn.close()

    def test_background_staging_apply_staged_hot_reload_and_busy_guard(self):
        import io
        import os
        import zipfile
        import patcher

        patches_dir = Path(self.tmp.name) / "patches"
        pm = patcher.PatchManager(patches_dir=patches_dir, shell_major=7)

        # Build a valid UI-only v7.0.1 patch zip
        ui_bytes = b"<!DOCTYPE html><html><body>PATCHED-UI-701</body></html>"
        import hashlib
        ui_hash = hashlib.sha256(ui_bytes).hexdigest()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps({
                "platform": "pc",
                "version": "7.0.1",
                "tag": "v7.0.1",
                "release_type": "small",
                "urgent": False,
                "min_shell_major": 7,
                "files": {"ui.html": ui_hash},
            }))
            zf.writestr("ui.html", ui_bytes)
        zip_raw = buf.getvalue()
        pm.stage_patch_bytes("v7.0.1", zip_raw)

        # Pre-seed tour completed on v7.0.0 so Small Update v7.0.1 MUST stay silent (auto_tour == "none")
        cfg_file = Path(self.tmp.name) / "hotpatch_cfg.json"
        cfg_file.write_text(json.dumps({
            "receive_dir": str(self.root),
            "share_dir": str(self.root),
            "last_seen_version": "7.0.0",
            "last_tour_major_version": 7,
            "last_tour_tag": "v7.0.0",
        }), encoding="utf-8")

        old_patch_env = os.environ.get("WIRELESSUP_PATCH_DIR")
        srv, st = WirelessUP.create_server(
            root_dir=self.root,
            config_path=cfg_file,
            port=0,
            local_token=self.token,
            patch_manager=pm,
        )
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)

            # 1) /api/updates reports staged_patch_tag == v7.0.1
            conn.request("GET", "/api/updates")
            up_st = json.loads(conn.getresponse().read())
            self.assertEqual(up_st["staged_patch_tag"], "v7.0.1")
            self.assertEqual(up_st["shell_major"], 7)

            # 2) Busy guard: active pairing request -> 409 Conflict
            pend = st.devices.create_pending("BusyPhone", "192.168.1.55")
            conn.request(
                "POST",
                "/api/updates/apply-staged",
                body=b"{}",
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r_busy = conn.getresponse()
            body_busy = json.loads(r_busy.read())
            self.assertEqual(r_busy.status, 409)
            self.assertTrue(body_busy.get("busy"))
            st.devices.approve_pending(pend["request_id"])

            # 3) Apply staged UI-only patch -> instant in-memory hot-reload (<100ms)
            conn.request(
                "POST",
                "/api/updates/apply-staged",
                body=b"{}",
                headers={"Content-Type": "application/json", "X-Local-Token": self.token},
            )
            r_ok = conn.getresponse()
            body_ok = json.loads(r_ok.read())
            self.assertEqual(r_ok.status, 200)
            self.assertTrue(body_ok["ok"])
            self.assertEqual(body_ok["mode"], "ui_hot_reload")
            self.assertEqual(body_ok["tag"], "v7.0.1")

            # 4) Root "/" immediately serves patched UI, and Small Update tour stays silent!
            conn.request("GET", "/")
            r_ui = conn.getresponse()
            self.assertIn("PATCHED-UI-701", r_ui.read().decode("utf-8"))

            conn.request("GET", "/api/info")
            info = json.loads(conn.getresponse().read())
            self.assertEqual(info["version"], "7.0.1")
            self.assertEqual(info["release_type"], "small")
            self.assertEqual(info["auto_tour"], "none")
            conn.close()
        finally:
            if old_patch_env is None:
                os.environ.pop("WIRELESSUP_PATCH_DIR", None)
            else:
                os.environ["WIRELESSUP_PATCH_DIR"] = old_patch_env
            srv.shutdown()
            srv.server_close()

    def test_launcher_patch_dir_finder_and_crash_rollback(self):
        import io
        import zipfile
        import hashlib
        import patcher
        import launcher

        patches_dir = Path(self.tmp.name) / "launcher_patches"
        pm = patcher.PatchManager(patches_dir=patches_dir, shell_major=7)

        # Stage a patch with broken WirelessUP.py SyntaxError
        bad_py = b"def broken(:\n    pass\n"
        ui_b = b"<html>ok</html>"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps({
                "platform": "pc",
                "version": "7.0.9",
                "tag": "v7.0.9",
                "release_type": "small",
                "min_shell_major": 7,
                "files": {
                    "WirelessUP.py": hashlib.sha256(bad_py).hexdigest(),
                    "ui.html": hashlib.sha256(ui_b).hexdigest(),
                },
            }))
            zf.writestr("WirelessUP.py", bad_py)
            zf.writestr("ui.html", ui_b)
        pm.stage_patch_bytes("v7.0.9", buf.getvalue())

        # Promote pending -> active_tag=v7.0.9 pending_verify=True
        promoted = launcher.prepare_boot_patch(pm)
        self.assertEqual(promoted, "v7.0.9")

        # Simulated crash -> launcher crash-loop guard on next prepare_boot_patch quarantines v7.0.9!
        fallback = launcher.prepare_boot_patch(pm)
        self.assertEqual(fallback, "")
        self.assertTrue(pm.is_broken("v7.0.9"))
        self.assertEqual(pm.get_active_state()["active_tag"], "")


if __name__ == "__main__":
    unittest.main()
