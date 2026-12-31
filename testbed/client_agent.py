"""Client and attacker for the Kali VM: replays a simulated session against the real gateway.

This is the end-to-end fidelity check. Traffic, compromise and the closed-loop attacker are the simulator's
own objects. Every policy decision and every key exchange happens on the gateway VM. Simulated time runs
faster than real time, so rotation times can be compared with the simulator while latencies are measured.
A progress line shows how much simulated time has passed.
Usage: python testbed/client_agent.py --gateway 192.168.56.10 --policy bbkr --regime hybrid
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import socket
import sys
import time
from collections.abc import Generator
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import simpy
from simpy.core import EmptySchedule

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "testbed")]

from kem import KeyExchange  # noqa: E402
from wire import PORT, Channel, lab_address  # noqa: E402

from rotation.progress import Progress  # noqa: E402
from rotation.runner import Job, prepare, read_seeds  # noqa: E402
from rotation.sim_core import Calibration, KeyManager, Rotation  # noqa: E402

FINISH = b"rotation finished"


class RemotePolicy:
    """Stands in for the policy: forwards telemetry to the gateway and returns its decision."""

    def __init__(self, channel: Channel, name: str) -> None:
        """Keep the connection."""
        self.channel, self.name = channel, name
        self.answer: dict[str, Any] = {"rotate": False}
        self.rotated_at = 0.0

    def observe(self, sample: Any, t: float) -> None:
        """Send one epoch of telemetry."""
        self.answer = self.channel.ask({"op": "observe", "t": t, "sample": asdict(sample)})

    def should_rotate(self, t: float) -> bool:
        """Return the gateway's decision for this epoch."""
        return bool(self.answer["rotate"])

    def on_rotation(self, t: float) -> None:
        """Remember the time; it is sent together with the receipt."""
        self.rotated_at = t

    def on_receipt(self, false_positive: bool) -> None:
        """Tell the gateway's policy that the rotation is complete."""
        self.channel.ask({"op": "rotated", "t": self.rotated_at, "false_positive": false_positive})


class RemoteKeys(KeyManager):
    """Key manager whose rotations are real key exchanges over the network."""

    channel: Channel
    exchange: KeyExchange
    measurements: list[dict[str, float]]

    def rotate(self, reason: str, compromised: bool = False) -> Generator[Any, Any, None]:
        """Exchange keys with the gateway and advance simulated time by the measured latency."""
        self.busy = True
        start = self.env.now
        measured = exchange_once(self.channel, self.exchange)
        yield self.env.timeout(measured["latency_s"])
        self.busy = False
        self.created_at, self.bytes_encrypted = self.env.now, 0.0
        self.measurements.append(measured)
        rotation = Rotation(start, self.env.now, reason, compromised)
        self.rotations.append(rotation)
        for listener in self.listeners:
            listener(rotation)


def exchange_once(channel: Channel, exchange: KeyExchange) -> dict[str, float]:
    """Run one rotation and return its latency and CPU times, all from this machine's monotonic clock.

    Latency = generate + request and reply + finish + half the round trip of the finish message, which is
    the moment the gateway has the new key (1.5 round trips). No clock is compared across machines.
    """
    begin, cpu = time.perf_counter(), time.process_time_ns()
    share = exchange.generate()
    generated_cpu = time.process_time_ns() - cpu
    answer = channel.ask({"op": "exchange", "share": base64.b64encode(share.public).decode()})
    reply = base64.b64decode(answer["reply"])
    cpu = time.process_time_ns()
    secret = exchange.finish(share, reply)
    finished_cpu = time.process_time_ns() - cpu
    proof = hmac.new(secret, FINISH, hashlib.sha256).hexdigest()
    sent = time.perf_counter()
    channel.ask({"op": "finish", "proof": proof})
    done = time.perf_counter()
    return {"latency_s": (sent - begin) + (done - sent) / 2.0,
            "client_cpu_s": (generated_cpu + finished_cpu) / 1e9, "gateway_cpu_s": float(answer["cpu_s"]),
            "bytes_up": float(len(share.public)), "bytes_down": float(len(reply))}


def connect(gateway: str, port: int, job: Job) -> Channel:
    """Open the connection and announce the job."""
    channel = Channel(socket.create_connection((lab_address(gateway), port), timeout=30))
    channel.ask({"op": "start", "job": asdict(job)})
    return channel


def advance(env: simpy.Environment, horizon_s: float, label: str) -> None:
    """Run a session to its end while showing the simulated time reached.

    It does what `env.run()` does, one event at a time, so the events keep their order.
    """
    with Progress(horizon_s / 3600.0, label, "sim hours") as meter:
        try:
            while True:
                env.step()
                meter.set(env.now / 3600.0)
        except EmptySchedule:
            pass


def run_scenario(gateway: str, port: int, job: Job) -> dict[str, Any]:
    """Run one job against the gateway and once in the simulator, and compare the two."""
    channel = connect(gateway, port, job)
    horizon = float(Calibration.load().override(job.overrides).get("simulation.horizon_s"))
    session = prepare(job)
    keys = session.keys
    keys.__class__ = RemoteKeys  # same state and listeners, but real exchanges from here on
    assert isinstance(keys, RemoteKeys)
    keys.channel, keys.exchange, keys.measurements = channel, KeyExchange(job.regime), []
    session.policy = RemotePolicy(channel, job.policy)
    advance(session.env, horizon, f"testbed replay: {job.policy}, {job.regime}")
    channel.connection.close()

    reference = prepare(job)
    advance(reference.env, horizon, "simulator reference")
    real, simulated = ([r.start for r in s.keys.rotations] for s in (session, reference))
    latency = [m["latency_s"] for m in keys.measurements]
    return {"job": asdict(job), "rotations_testbed": len(real), "rotations_simulated": len(simulated),
            "same_rotation_times": real == simulated,
            "mean_exposure_s_testbed": float(np.mean([e.duration for e in session.exposures] or [0.0])),
            "mean_exposure_s_simulated": float(np.mean([e.duration for e in reference.exposures] or [0.0])),
            "median_latency_s_testbed": float(np.median(latency)) if latency else None,
            "median_latency_s_simulated":
                float(np.median([r.latency for r in reference.keys.rotations])) if simulated else None}


def main() -> int:
    """Run one scenario, print the comparison and optionally save it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", type=lab_address, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--policy", default="bbkr")
    parser.add_argument("--regime", choices=("classical", "hybrid"), default="hybrid")
    parser.add_argument("--influence", type=float, default=0.5)
    parser.add_argument("--lag", type=float, default=300.0)
    parser.add_argument("--hours", type=float, default=24.0, help="simulated hours")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    job = Job(args.policy, args.regime, args.influence, args.lag, read_seeds("tune")[0],
              overrides={"simulation.horizon_s": args.hours * 3600.0})
    text = json.dumps(run_scenario(args.gateway, args.port, job), indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
