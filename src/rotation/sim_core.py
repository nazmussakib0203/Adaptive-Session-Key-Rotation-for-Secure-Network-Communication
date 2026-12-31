"""The simulation core: calibration loader, link, gateway, key manager and the session loop.

Every policy runs against this same client, gateway and link, so only the signal and the attacker differ.
REPORT: Rotation is modelled as a fresh key exchange of 1.5 round trips, following the request,
response and finish messages of the TLS Extended Key Update draft.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import simpy
import yaml

CALIBRATION_PATH = Path(__file__).resolve().parents[2] / "configs" / "calibration.yaml"


class Calibration:
    """Read-only access to calibration.yaml by dotted name, for example `get("bbkr.tau")`."""

    def __init__(self, entries: dict[str, Any]) -> None:
        """Keep the parsed file."""
        self._entries = entries

    @classmethod
    def load(cls, path: Path = CALIBRATION_PATH) -> Calibration:
        """Parse the YAML file at `path`."""
        return cls(yaml.safe_load(path.read_text()))

    def entry(self, name: str) -> dict[str, Any]:
        """Return the full record (value, unit, source); raise KeyError if it is unknown."""
        node: Any = self._entries
        for part in name.split("."):
            node = node[part]
        return node

    def get(self, name: str) -> Any:
        """Return only the value of a parameter."""
        return self.entry(name)["value"]

    def override(self, changes: dict[str, Any]) -> Calibration:
        """Return a copy with some values replaced, for sensitivity analyses."""
        copy = yaml.safe_load(yaml.safe_dump(self._entries))
        result = Calibration(copy)
        for name, value in changes.items():
            result.entry(name)["value"] = value
        return result

    def names(self) -> list[str]:
        """List every parameter as section.name."""
        return [f"{section}.{key}" for section, items in self._entries.items() for key in items]


@dataclass(frozen=True)
class RotationCost:
    """Cost of one key exchange, split by side as the proposal requires (Section 5.3).

    CPU in seconds; bytes are the key shares sent up (client to gateway) and down. `client_delay_s` is
    the elapsed time the client needs to prepare its key share.
    """

    client_cpu_s: float
    gateway_cpu_s: float
    bytes_up: int
    bytes_down: int
    client_delay_s: float = 0.0


@dataclass(frozen=True)
class Rotation:
    """One completed rotation: start and end times and what triggered it."""

    start: float
    end: float
    reason: str
    compromised: bool

    @property
    def latency(self) -> float:
        """Seconds from the decision to the new key being in use on both sides."""
        return self.end - self.start


class LinkFailure(Exception):
    """Raised when one message is lost more often than the retry limit allows."""


class Link:
    """Symmetric link with latency, uniform jitter and independent packet loss."""

    def __init__(self, calibration: Calibration, rng: np.random.Generator) -> None:
        """Read the link parameters and keep the link's own random stream."""
        self.latency = float(calibration.get("link.one_way_latency_s"))
        self.jitter = float(calibration.get("link.jitter_s"))
        self.loss = float(calibration.get("link.loss"))
        self.timeout = float(calibration.get("link.initial_timeout_s"))
        self.max_retries = int(calibration.get("link.max_retries"))
        self.mss = int(calibration.get("link.mss_bytes"))
        self.rng = rng

    def message_delay(self, size_bytes: int = 0) -> float:
        """Return the delivery time of one message, including retransmissions.

        A message fails if any of its packets is lost: p = 1 - (1 - loss)^packets. Each loss costs a
        timeout that doubles, as in RFC 6298.
        """
        packets = max(1, math.ceil(size_bytes / self.mss))
        failure = 1.0 - (1.0 - self.loss) ** packets
        delay, timeout = 0.0, self.timeout
        for _ in range(self.max_retries + 1):
            if self.rng.random() >= failure:
                return delay + self.latency + self.jitter * float(self.rng.uniform(-1.0, 1.0))
            delay += timeout
            timeout *= 2.0
        raise LinkFailure(f"message lost {self.max_retries + 1} times")


class Policy(Protocol):
    """Interface every rotation policy implements (see policies/base.py)."""

    name: str

    def observe(self, telemetry: Any, t: float) -> None:
        """Take in the telemetry of one epoch."""

    def should_rotate(self, t: float) -> bool:
        """Say whether to rotate now."""

    def on_rotation(self, t: float) -> None:
        """React to a completed rotation."""


@dataclass
class KeyManager:
    """Holds the session key's age and performs rotations over the link and the gateway."""

    env: simpy.Environment
    link: Link
    gateway: simpy.Resource
    cost: RotationCost
    created_at: float = 0.0
    bytes_encrypted: float = 0.0
    busy: bool = False
    failures: int = 0
    load: Any = None  # optional crypto_cost.GatewayLoad
    rotations: list[Rotation] = field(default_factory=list)
    listeners: list[Callable[[Rotation], None]] = field(default_factory=list)

    def age(self) -> float:
        """Return the seconds since the current key came into use."""
        return self.env.now - self.created_at

    def _queued_work(self) -> float:
        """Return the seconds of other sessions' work ahead of this request."""
        if self.load is None or self.env.now <= 0:
            return 0.0
        return float(self.load.waiting_time((len(self.rotations) + 1) / self.env.now))

    def rotate(self, reason: str, compromised: bool = False) -> Generator[simpy.Event, Any, None]:
        """Run one key exchange as a SimPy process.

        Time = client preparation + request + gateway queue + gateway CPU + response + finish.
        SIMPLIFICATION: client time is charged before the request; its split between key generation and
        decapsulation does not change the total.
        """
        if self.busy:
            return  # The draft allows only one update at a time.
        self.busy = True
        start = self.env.now
        try:
            # The published delay of the client layer is used when there is one; CPU time covers the
            # whole transaction, not just this step, so it is only a fallback.
            prepare = self.cost.client_delay_s or self.cost.client_cpu_s
            yield self.env.timeout(prepare + self.link.message_delay(self.cost.bytes_up))
            with self.gateway.request() as slot:
                yield slot
                yield self.env.timeout(self._queued_work() + self.cost.gateway_cpu_s)
            yield self.env.timeout(self.link.message_delay(self.cost.bytes_down))
            yield self.env.timeout(self.link.message_delay())
        except LinkFailure:
            # The old key stays in use, so the exposure window correctly keeps growing.
            self.failures += 1
            return
        finally:
            self.busy = False
        self.created_at = self.env.now
        self.bytes_encrypted = 0.0
        rotation = Rotation(start, self.env.now, reason, compromised)
        self.rotations.append(rotation)
        for listener in self.listeners:
            listener(rotation)


def spawn_streams(seed: int, names: tuple[str, ...]) -> dict[str, np.random.Generator]:
    """Give each named component its own independent generator derived from one seed.

    Streams depend only on the seed and the position of the name, so adding draws in one component
    never changes another. This is what gives all policies identical traffic for a seed.
    """
    children = np.random.SeedSequence(seed).spawn(len(names))
    return {name: np.random.default_rng(child) for name, child in zip(names, children, strict=True)}


@dataclass(frozen=True)
class Exposure:
    """One compromise: when it happened, how long the stolen key stayed valid, and how it ended.

    `censored` is True when the run ended first, so the true duration is longer.
    `throughput` is the attacker's average share of unconstrained throughput while visible.
    """

    start: float
    duration: float
    visible_for: float
    censored: bool
    throughput: float


class Session:
    """Runs one policy against one trace, optionally with a closed-loop adversary.

    Exposure = time from compromise to the end of the next successful rotation that *began* after the
    compromise. A rotation already in flight does not count, because its state may have been stolen.
    """

    def __init__(self, keys: KeyManager, policy: Any, model: Any, adversary: Any = None) -> None:
        """Wire the components together and listen for completed rotations."""
        self.env, self.keys, self.policy, self.model = keys.env, keys, policy, model
        self.adversary = adversary
        self.exposures: list[Exposure] = []
        self.compromised_at: float | None = None
        self.visible_from = math.inf
        self.next_compromise = 0
        self.visible_epochs = 0
        self.throughput_sum = 0.0
        self.trace_hook: Callable[[float, Any, Any], None] | None = None
        keys.listeners.append(self._on_rotation)

    def _on_rotation(self, rotation: Rotation) -> None:
        """Tell the policy and the adversary, and close the exposure window if there is one."""
        now = rotation.end
        self.policy.on_rotation(now)
        self.policy.on_receipt(not rotation.compromised)
        evicted = self.compromised_at is not None and rotation.start >= self.compromised_at
        if self.adversary is not None:
            self.adversary.on_rotation(now, evicted, now >= self.visible_from)
        if evicted:
            self._close(now, censored=False)

    def _close(self, now: float, censored: bool) -> None:
        """Record the current exposure window and forget the stolen key."""
        assert self.compromised_at is not None
        share = self.throughput_sum / self.visible_epochs if self.visible_epochs else 1.0
        self.exposures.append(Exposure(self.compromised_at, now - self.compromised_at,
                                       max(0.0, now - self.visible_from), censored, share))
        self.compromised_at, self.visible_from = None, math.inf
        self.visible_epochs, self.throughput_sum = 0, 0.0

    def _update_compromise(self, now: float) -> None:
        """Start any compromise that is due; one that falls inside an open window is ignored."""
        times = self.model.trace.compromise_times
        while self.next_compromise < len(times) and times[self.next_compromise] <= now:
            if self.compromised_at is None:
                self.compromised_at = float(times[self.next_compromise])
                quiet = float(self.model.trace.quiet_periods[self.next_compromise])
                self.visible_from = self.compromised_at + quiet
            self.next_compromise += 1

    def run(self) -> Generator[simpy.Event, Any, None]:
        """Step through every epoch: update the attack, sample telemetry, ask the policy."""
        epoch = self.model.trace.epoch_s
        for i in range(self.model.trace.epochs):
            yield self.env.timeout(epoch)
            now = self.env.now
            self._update_compromise(now)
            visible = now >= self.visible_from
            hide: float | tuple[float, float, float] = 0.0
            inject = 0.0
            shown = float(visible)
            if self.adversary is not None:
                move = self.adversary.act(now, visible, self.compromised_at)
                shown, hide, inject = move.shown, move.hide, move.inject
                self.throughput_sum += move.throughput if visible else 0.0
            else:
                self.throughput_sum += float(visible)
            self.visible_epochs += int(visible)
            sample = self.model.sample(i, shown, hide, inject)
            self.policy.observe(sample, now)
            self.keys.bytes_encrypted += sample.records * sample.payload
            if self.trace_hook is not None:
                self.trace_hook(now, sample, self)
            if not self.keys.busy and self.policy.should_rotate(now):
                self.env.process(self.keys.rotate(self.policy.name, self.compromised_at is not None))
        # Let a rotation that is still in flight finish, then close an open window as censored.
        while self.keys.busy:
            yield self.env.timeout(epoch)
        if self.compromised_at is not None:
            self._close(self.env.now, censored=True)


def build_session(
    calibration: Calibration, policy: Any, model: Any, cost: RotationCost,
    link_rng: np.random.Generator, adversary: Any = None, load: Any = None,
) -> Session:
    """Create an environment, a link, a gateway and a key manager, and return a ready session."""
    env = simpy.Environment()
    gateway = simpy.Resource(env, int(calibration.get("gateway.cores")))
    keys = KeyManager(env, Link(calibration, link_rng), gateway, cost, load=load)
    session = Session(keys, policy, model, adversary)
    env.process(session.run())
    return session
