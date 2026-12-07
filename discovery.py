"""UDP LAN Auto-Discovery responder so the Android app finds the laptop in 1 tap (no QR needed)."""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import Callable

DISCOVERY_PORT = 48585
DISCOVER_MAGIC = b"WIRELESSUP_DISCOVER"


class DiscoveryResponder:
    """Listens on UDP port 48585 for DISCOVER pings and optionally emits periodic LAN beacons."""

    def __init__(
        self,
        get_payload: Callable[[], dict],
        port: int = DISCOVERY_PORT,
        broadcast_interval: float = 3.0,
    ) -> None:
        self._get_payload = get_payload
        self._port = port
        self._broadcast_interval = broadcast_interval
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self.bound_port: int = port

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        sock.settimeout(0.5)
        try:
            sock.bind(("0.0.0.0", self._port))
        except OSError:
            sock.close()
            return
        self._sock = sock
        self.bound_port = sock.getsockname()[1]
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WirelessUP-Discovery")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _encoded(self) -> bytes:
        return json.dumps(self._get_payload()).encode("utf-8")

    def _loop(self) -> None:
        last_bcast = 0.0
        while not self._stop.is_set() and self._sock is not None:
            try:
                data, addr = self._sock.recvfrom(1024)
                if data.strip().startswith(DISCOVER_MAGIC):
                    self._sock.sendto(self._encoded(), addr)
            except socket.timeout:
                pass
            except OSError:
                break

            if self._broadcast_interval > 0:
                now = time.monotonic()
                if now - last_bcast >= self._broadcast_interval:
                    last_bcast = now
                    try:
                        self._sock.sendto(self._encoded(), ("255.255.255.255", self._port))
                    except OSError:
                        pass
