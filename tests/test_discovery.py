import json
import socket
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discovery


class TestUdpDiscovery(unittest.TestCase):
    def test_responder_answers_discover_ping_with_laptop_metadata(self):
        payload = {
            "app": "WirelessUP",
            "name": "TEST-LAPTOP",
            "ip": "10.0.0.5",
            "ips": ["10.0.0.5"],
            "port": 8080,
            "version": "4.0.0",
        }
        srv = discovery.DiscoveryResponder(lambda: payload, port=0, broadcast_interval=0)
        srv.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli:
                cli.settimeout(2.0)
                cli.sendto(discovery.DISCOVER_MAGIC, ("127.0.0.1", srv.bound_port))
                raw, _ = cli.recvfrom(4096)
            reply = json.loads(raw.decode("utf-8"))
            self.assertEqual(reply["app"], "WirelessUP")
            self.assertEqual(reply["name"], "TEST-LAPTOP")
            self.assertEqual(reply["port"], 8080)
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
