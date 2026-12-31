"""Closed-loop adversary: watches rotations, picks an action and pays for stealth in throughput.

Two parameters are swept: the share of telemetry it can influence and the lag with which it responds.
REPORT: The adversary reacts only to what it has observed: past rotations, whether they evicted it, and
its own state. It never sees the policy's score, threshold or future decisions.
REPORT: Hiding everything leaves 7 % of unconstrained throughput. This figure was measured for TRE and is
applied to every policy, which is a known bias.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from rotation.sim_core import Calibration

Goal = Literal["suppress", "induce"]


@dataclass(frozen=True)
class Move:
    """What the attacker does in one epoch, in the terms the telemetry model understands.

    `throughput` is the share of unconstrained attack speed that remains. A refused move has
    `allowed=False`, a reason, and no effect.
    """

    shown: float = 0.0
    hide: float | tuple[float, float, float] = 0.0
    inject: float = 0.0
    throughput: float = 1.0
    action: str = "none"
    allowed: bool = True
    reason: str = ""


@dataclass(frozen=True)
class Situation:
    """What an action may look at: time, own state and the chosen stealth level."""

    now: float
    visible: bool
    compromised_at: float | None
    stealth: float
    influence: float
    epoch_index: int


class Adversary:
    """Suppresses rotations while it holds a key, or provokes them to waste resources.

    Suppression loop: an eviction raises stealth one step. At full stealth another eviction switches to
    the next action. A long undisturbed hold lowers stealth again to regain throughput.
    """

    def __init__(
        self, calibration: Calibration, policy: str, influence: float, lag_s: float,
        goal: Goal = "suppress", min_throughput: float | None = None,
    ) -> None:
        """Set the swept parameters. `min_throughput` is the stealth budget (default: the 7 % bound)."""
        if not 0.0 <= influence <= 1.0:
            raise ValueError(f"influence must be between 0 and 1, got {influence}")
        if lag_s < 0.0:
            raise ValueError(f"lag must not be negative, got {lag_s}")

        def value(name: str) -> float:
            return float(calibration.get(f"adversary.{name}"))

        self.influence, self.lag, self.goal = influence, lag_s, goal
        self.max_loss = 1.0 - value("full_evasion_throughput")
        self.min_throughput = 1.0 - self.max_loss if min_throughput is None else min_throughput
        self.stealth, self.step = value("initial_stealth"), value("stealth_step")
        self.comfortable = value("comfortable_hold_s")
        self.provoke_every = value("provoke_every_s")
        self.drift_s = value("baseline_events") * float(calibration.get("simulation.epoch_s"))
        self.actions: dict[str, Callable[[Situation], Move]] = {
            "mimic": self.mimic,
            "pulse": self.pulse,
            "baseline_drift": self.baseline_drift,
            "poison_threshold": self.poison_threshold,
            "flatten_content": self.shape_always,
            "steer_conditions": self.shape_always,
            "induce_rotation": self.induce_rotation,
            "blend": self.blend,
        }
        menus = {
            "bbkr": ["pulse", "mimic", "baseline_drift"],
            "tre": ["mimic", "poison_threshold"],
            "calis": ["flatten_content"],
            "rocket": ["steer_conditions"],
        }
        self.menu = ["induce_rotation"] if goal == "induce" else menus.get(policy, ["mimic"])
        # A named menu replaces the usual one; RQ3 uses this for strategies held back during tuning.
        self.menu = [str(name) for name in calibration.get("adversary.menu")] or self.menu
        self.choice = 0
        self.last_rotation = 0.0
        self.last_provocation = -self.provoke_every
        self.held_since: float | None = None
        self.epoch_index = 0

    def cost(self, stealth: float) -> float:
        """Return the throughput left: 1 - 0.93 * influence * stealth. SOURCE: [4] for the end point."""
        return 1.0 - self.max_loss * self.influence * stealth

    # Actions. Each one is callable on its own, so the console uses exactly the same code.

    def mimic(self, s: Situation) -> Move:
        """Slow down and imitate benign behaviour: hide = influence * stealth in every channel."""
        return Move(float(s.visible), self.influence * s.stealth, 0.0, self.cost(s.stealth))

    def pulse(self, s: Situation) -> Move:
        """Act in single-epoch bursts, shorter than BBKR's smoothing memory.

        The share of active epochs is 1 - 0.93 * stealth, so the average throughput equals `cost`.
        Between bursts the influenced share of the signature is absent.
        """
        duty = 1.0 - self.max_loss * s.stealth
        # Spread the active epochs evenly: active when the running count of duty passes an integer.
        active = int((s.epoch_index + 1) * duty) > int(s.epoch_index * duty)
        share = 1.0 if active else 1.0 - self.influence
        return Move(float(s.visible), 0.0 if active else self.influence, 0.0, share)

    def blend(self, s: Situation) -> Move:
        """Burst and imitate at once: half the stealth goes into pauses, half into mimicry.

        Throughput = duty * (1 - 0.93 * influence * stealth / 2). Not in any default menu: this is the RQ3
        strategy that the hardened policy never met during tuning.
        """
        burst = self.pulse(Situation(s.now, s.visible, s.compromised_at, s.stealth / 2.0, s.influence,
                                     s.epoch_index))
        hidden = max(float(burst.hide if not isinstance(burst.hide, tuple) else 0.0),
                     self.influence * s.stealth / 2.0)
        return Move(burst.shown, hidden, 0.0, burst.throughput * self.cost(s.stealth / 2.0))

    def baseline_drift(self, s: Situation) -> Move:
        """Change context slowly so that BBKR's rolling 500-event baseline absorbs it.

        Hides the contextual channel progressively; the other channels only as far as `mimic` at half
        stealth. SIMPLIFICATION: the baseline itself is not simulated; absorption is linear in time.
        """
        held = 0.0 if s.compromised_at is None else s.now - s.compromised_at
        absorbed = self.influence * min(1.0, held / self.drift_s)
        other = self.influence * s.stealth / 2.0
        return Move(float(s.visible), (other, max(absorbed, other), other), 0.0, self.cost(s.stealth))

    def poison_threshold(self, s: Situation) -> Move:
        """Feed TRE false alarms between compromises so that theta rises; mimic while holding a key."""
        if s.compromised_at is not None:
            return self.mimic(s)
        if s.now - self.last_provocation >= self.provoke_every:
            self.last_provocation = s.now
            return Move(inject=self.influence)
        return Move()

    def shape_always(self, s: Situation) -> Move:
        """Keep entropy and payload low (CALIS), or operating conditions slow (ROCKET), at all times.

        Both policies plan the next key from current conditions, so shaping only pays if it is constant.
        """
        return self.mimic(s)

    def induce_rotation(self, s: Situation) -> Move:
        """Fake anomalies to force needless rotations (denial of service)."""
        return Move(float(s.visible), 0.0, self.influence, 1.0)

    def attempt(self, name: str, s: Situation) -> Move:
        """Run one named action, or refuse it when it would break the stealth budget."""
        move = self.actions[name](s)
        if self.cost(s.stealth) < self.min_throughput - 1e-12 and name != "induce_rotation":
            return Move(float(s.visible), action=name, allowed=False,
                        reason=f"throughput would fall below {self.min_throughput:.0%}")
        return Move(move.shown, move.hide, move.inject, move.throughput, name)

    def act(self, now: float, visible: bool, compromised_at: float | None) -> Move:
        """Choose this epoch's move from observed history only.

        The attacker can respond only once `lag` seconds have passed since the last thing it had to react
        to: the latest rotation, or the start of its access if that came later.
        """
        self.epoch_index += 1
        if compromised_at is not None:
            self.held_since = compromised_at
        event = max(self.last_rotation, compromised_at or 0.0)
        if now - event < self.lag or self.influence == 0.0:
            return Move(shown=float(visible))
        situation = Situation(now, visible, compromised_at, self.stealth, self.influence, self.epoch_index)
        return self.attempt(self.menu[self.choice], situation)

    def on_rotation(self, now: float, evicted: bool, was_visible: bool) -> None:
        """Learn from an observed rotation: an eviction after a short hold means more stealth is needed."""
        self.last_rotation = now
        if not evicted:
            return
        held = now - self.held_since if self.held_since is not None else 0.0
        self.held_since = None
        if held >= self.comfortable:
            self.stealth = max(0.0, self.stealth - self.step)
            return
        if self.stealth < 1.0 and self.cost(self.stealth + self.step) >= self.min_throughput - 1e-12:
            self.stealth = min(1.0, self.stealth + self.step)
        else:
            self.choice = (self.choice + 1) % len(self.menu)
