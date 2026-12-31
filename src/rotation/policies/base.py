"""Common base class of all rotation policies.

Every policy offers the same few methods, so the signals can be compared without changing the harness.
"""

from __future__ import annotations

from typing import Any


class BasePolicy:
    """Default behaviour: remember when the key was made and never rotate."""

    name = "base"

    def __init__(self) -> None:
        """Start with a key created at time zero."""
        self.key_created_at = 0.0
        self.signal = 0.0
        self.threshold = 0.0

    def observe(self, telemetry: Any, t: float) -> None:
        """Update the signal from one epoch of telemetry; the base class ignores it."""

    def should_rotate(self, t: float) -> bool:
        """Return True when the policy wants a new key at time `t`."""
        return False

    def on_rotation(self, t: float) -> None:
        """Note that a fresh key came into use at time `t`."""
        self.key_created_at = t

    def key_age(self, t: float) -> float:
        """Return the age of the current key in seconds."""
        return t - self.key_created_at

    def on_receipt(self, false_positive: bool) -> None:
        """Learn whether the last rotation was a false alarm; only TRE uses this."""
