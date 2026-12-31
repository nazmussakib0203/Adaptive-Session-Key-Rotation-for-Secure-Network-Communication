"""Message format and address check shared by the two lab agents.

One JSON object per line over TCP. Both agents refuse any address outside the isolated lab network.
"""

from __future__ import annotations

import ipaddress
import json
import socket
from typing import Any

LAB_NETWORK = ipaddress.ip_network("192.168.56.0/24")
PORT = 9443
MAX_LINE = 65536


def lab_address(text: str) -> str:
    """Return `text` if it is loopback or inside the lab network; otherwise raise ValueError."""
    address = ipaddress.ip_address(text)
    if address.is_loopback or address in LAB_NETWORK:
        return text
    raise ValueError(f"{text} is outside the lab network {LAB_NETWORK}")


class Channel:
    """A TCP connection that carries JSON lines."""

    def __init__(self, connection: socket.socket) -> None:
        """Wrap a connected socket; small messages are sent at once so that timings are honest."""
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.connection, self.reader = connection, connection.makefile("rb")

    def send(self, message: dict[str, Any]) -> None:
        """Send one message."""
        self.connection.sendall(json.dumps(message).encode() + b"\n")

    def receive(self) -> dict[str, Any] | None:
        """Return the next message, or None when the other side has closed the connection."""
        line = self.reader.readline(MAX_LINE)
        if not line:
            return None
        if not line.endswith(b"\n"):
            raise ValueError("message too long or cut off")
        message = json.loads(line)
        if not isinstance(message, dict):
            raise ValueError("a message must be an object")
        return message

    def ask(self, message: dict[str, Any]) -> dict[str, Any]:
        """Send a message and return the answer; raise if the gateway reports an error."""
        self.send(message)
        answer = self.receive()
        if answer is None or "error" in answer:
            raise RuntimeError(f"gateway: {answer['error'] if answer else 'connection closed'}")
        return answer
