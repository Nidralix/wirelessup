import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import transfer
import win_native
import WirelessUP


class TestDailyInnovations(unittest.TestCase):
    def test_open_safe_url_allows_only_http_and_https(self):
        with mock.patch.object(win_native.webbrowser, "open", return_value=True) as wb:
            self.assertTrue(win_native.open_safe_url("https://example.com/path?a=1"))
            self.assertTrue(win_native.open_safe_url("http://192.168.1.5:8080"))
            self.assertEqual(wb.call_count, 2)
            self.assertFalse(win_native.open_safe_url("file:///C:/Windows/cmd.exe"))
            self.assertFalse(win_native.open_safe_url("javascript:alert(1)"))
            self.assertFalse(win_native.open_safe_url("not a url"))
            self.assertEqual(wb.call_count, 2)

    def test_extract_otp_code_finds_verification_codes_and_ignores_plain_chat(self):
        self.assertEqual(transfer.extract_otp_code("Bank", "Kode OTP Anda adalah 482910. Jangan bagikan."), "482910")
        self.assertEqual(transfer.extract_otp_code("Google", "G-918273 is your verification code"), "918273")
        self.assertEqual(transfer.extract_otp_code("Auth", "验证码 550192 有效期5分钟"), "550192")
        self.assertEqual(transfer.extract_otp_code("Chat", "Ketemu jam 1930 ya di kafe"), "")

    def test_execute_remote_action_rejects_unknown_commands(self):
        self.assertFalse(win_native.execute_remote_action("format_disk"))
        self.assertFalse(win_native.execute_remote_action(""))

    def test_remote_and_phone_notif_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "From HP"
            root.mkdir()
            cfg = Path(td) / "cfg.json"
            tok = "tok-5c"
            srv, st = WirelessUP.create_server(root_dir=root, config_path=cfg, port=0, local_token=tok, ui_html_override="<html/>")
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
                # Remote endpoint
                with mock.patch.object(WirelessUP.win_native, "execute_remote_action", return_value=True) as mock_rem:
                    conn.request("POST", "/api/remote", body=json.dumps({"action": "play_pause"}), headers={"Content-Type": "application/json"})
                    r = conn.getresponse()
                    self.assertEqual(r.status, 200)
                    self.assertTrue(json.loads(r.read())["ok"])
                    mock_rem.assert_called_once_with("play_pause")

                # Phone notification + OTP extraction
                conn.request(
                    "POST",
                    "/api/phone-notif",
                    body=json.dumps({"app": "Messages", "title": "Bank", "body": "Your OTP code is 773419"}),
                    headers={"Content-Type": "application/json"},
                )
                rn = conn.getresponse()
                body_n = json.loads(rn.read())
                self.assertEqual(rn.status, 200)
                self.assertEqual(body_n["item"]["otp"], "773419")

                conn.request("GET", "/api/phone-notif")
                rl = json.loads(conn.getresponse().read())
                self.assertEqual(len(rl["items"]), 1)
                self.assertEqual(rl["items"][0]["otp"], "773419")
                conn.close()
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
