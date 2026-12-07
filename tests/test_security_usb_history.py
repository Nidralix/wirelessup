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
import usb_bridge
import WirelessUP


class TestSecurityUsbHistory(unittest.TestCase):
    def test_trusted_device_store_pin_approve_forget_and_forget_all(self):
        store = transfer.TrustedDeviceStore()
        req = store.create_pending("Pixel 8", "192.168.1.20")
        self.assertEqual(len(req["pin"]), 4)
        wrong = "0000" if req["pin"] != "0000" else "9999"
        self.assertIsNone(store.verify_pin(req["request_id"], wrong))

        dev = store.verify_pin(req["request_id"], req["pin"])
        self.assertIsNotNone(dev)
        self.assertTrue(store.is_valid_token(dev["token"], "192.168.1.20"))
        listed = store.list_devices()
        self.assertEqual(len(listed), 1)
        self.assertNotIn("token", listed[0])

        req2 = store.create_pending("Galaxy S23", "192.168.1.21")
        dev2 = store.approve_pending(req2["request_id"])
        self.assertIsNotNone(dev2)
        polled = store.poll_status(req2["request_id"])
        self.assertTrue(polled["paired"])
        self.assertEqual(polled["token"], dev2["token"])

        self.assertTrue(store.forget(dev["id"]))
        self.assertFalse(store.is_valid_token(dev["token"]))
        self.assertTrue(store.is_valid_token(dev2["token"]))
        self.assertEqual(store.forget_all(), 1)
        self.assertFalse(store.is_valid_token(dev2["token"]))

    def test_transfer_history_caps_at_20_and_supports_remove_clear(self):
        hist = transfer.TransferHistory(max_items=20)
        for i in range(25):
            hist.record("phone_to_pc", f"f{i}.bin", 1024 * i, 42.5)
        items = hist.list_items()
        self.assertEqual(len(items), 20)
        self.assertEqual(items[0]["name"], "f24.bin")
        self.assertTrue(hist.remove(items[0]["id"]))
        hist.clear()
        self.assertEqual(hist.list_items(), [])

    def test_pairing_and_history_http_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "From HP"
            root.mkdir()
            cfg = Path(td) / "cfg.json"
            tok = "local-tok-5b"
            srv, st = WirelessUP.create_server(root_dir=root, config_path=cfg, port=0, local_token=tok, ui_html_override="<html/>")
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                port = srv.server_address[1]
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                # Request pairing
                conn.request("POST", "/api/pair/request", body=json.dumps({"device_name": "TestPhone"}), headers={"Content-Type": "application/json"})
                pr = json.loads(conn.getresponse().read())
                self.assertTrue(pr["pending"])
                req_id = pr["request_id"]

                # Approve locally
                conn.request("POST", "/api/pair/approve", body=json.dumps({"request_id": req_id}), headers={"Content-Type": "application/json", "X-Local-Token": tok})
                ap = json.loads(conn.getresponse().read())
                self.assertTrue(ap["approved"])

                # Poll status -> gets token
                conn.request("GET", f"/api/pair/status?id={req_id}")
                ps = json.loads(conn.getresponse().read())
                self.assertTrue(ps["paired"])
                self.assertTrue(len(ps["token"]) > 10)

                # List devices + Forget All
                conn.request("GET", "/api/devices", headers={"X-Local-Token": tok})
                devs = json.loads(conn.getresponse().read())
                self.assertEqual(len(devs["devices"]), 1)

                conn.request("DELETE", "/api/devices", headers={"X-Local-Token": tok})
                fa = json.loads(conn.getresponse().read())
                self.assertEqual(fa["devices"], [])

                # History endpoint
                st.history.record("phone_to_pc", "demo.zip", 2048, 35.0, path="demo.zip")
                conn.request("GET", "/api/history")
                hi = json.loads(conn.getresponse().read())
                self.assertEqual(len(hi["items"]), 1)
                self.assertEqual(hi["items"][0]["name"], "demo.zip")
                conn.close()
            finally:
                srv.shutdown()
                srv.server_close()

    def test_parse_adb_devices_filters_authorized_only(self):
        sample = (
            "List of devices attached\n"
            "R58N12345AB\tdevice\n"
            "emulator-5554\toffline\n"
            "XYZ999\tunauthorized\n"
            "AB12CD34\tdevice\n"
        )
        self.assertEqual(usb_bridge.parse_adb_devices(sample), ["R58N12345AB", "AB12CD34"])


if __name__ == "__main__":
    unittest.main()
