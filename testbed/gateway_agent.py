"""Gateway for the Ubuntu VM: runs the real policy code and answers real key exchanges.

The policy classes are imported from src/rotation, not rewritten. This is the other half of the
fidelity check.
Usage: python testbed/gateway_agent.py --listen 192.168.56.10
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import logging
import socketserver
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "testbed")]

from kem import KeyExchange  # noqa: E402
from wire import PORT, Channel, lab_address  # noqa: E402

from rotation.runner import STREAMS, Job, make_policy  # noqa: E402
from rotation.sim_core import Calibration, spawn_streams  # noqa: E402
from rotation.telemetry import Sample  # noqa: E402

FINISH = b"rotation finished"
log = logging.getLogger("gateway")


class ClientSession:
    """State of one connected client: its policy, its key exchange and the secret being agreed."""

    def __init__(self, job: dict[str, Any]) -> None:
        """Create the policy that the client's job names."""
        self.job = Job(**job)
        calibration = Calibration.load().override(self.job.overrides)
        self.policy = make_policy(self.job, calibration, spawn_streams(self.job.seed, STREAMS)["policy"])
        self.exchange = KeyExchange(self.job.regime)
        self.secret = b""

    def handle(self, message: dict[str, Any]) -> dict[str, Any]:
        """Answer one message."""
        operation = message["op"]
        if operation == "observe":
            values = message["sample"]
            sample = Sample(tuple(values.pop("bbkr")), **values)
            self.policy.observe(sample, message["t"])
            return {"rotate": self.policy.should_rotate(message["t"]), "signal": self.policy.signal,
                    "threshold": self.policy.threshold}
        if operation == "exchange":
            started = time.process_time_ns()
            reply, self.secret = self.exchange.respond(base64.b64decode(message["share"], validate=True))
            return {"reply": base64.b64encode(reply).decode(),
                    "cpu_s": (time.process_time_ns() - started) / 1e9}
        if operation == "finish":
            expected = hmac.new(self.secret, FINISH, hashlib.sha256).hexdigest()
            if not self.secret or not hmac.compare_digest(expected, str(message["proof"])):
                raise ValueError("the two sides did not agree on a secret")
            return {"ok": True}
        if operation == "rotated":
            self.policy.on_rotation(message["t"])
            self.policy.on_receipt(message["false_positive"])
            return {"ok": True}
        raise ValueError(f"unknown operation {operation!r}")


class Handler(socketserver.BaseRequestHandler):
    """Serves one client connection until it closes."""

    def handle(self) -> None:
        """Read messages in a loop. A bad message is answered with an error and ends the connection."""
        channel = Channel(self.request)
        session: ClientSession | None = None
        try:
            while (message := channel.receive()) is not None:
                if message.get("op") == "start":
                    session = ClientSession(message["job"])
                    log.info("start %s", message["job"])
                    channel.send({"ok": True})
                elif session is None:
                    raise ValueError("the first message must be start")
                else:
                    channel.send(session.handle(message))
        except (KeyError, TypeError, ValueError, RuntimeError) as problem:
            log.warning("rejected: %s", problem)
            channel.send({"error": str(problem)})
        except ConnectionError:
            log.info("client disconnected")


class Gateway(socketserver.ThreadingTCPServer):
    """TCP server bound to one lab address."""

    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    """Listen until interrupted."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", type=lab_address, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    with Gateway((args.listen, args.port), Handler) as server:
        log.info("listening on %s:%d", args.listen, args.port)
        server.serve_forever()


if __name__ == "__main__":
    main()
