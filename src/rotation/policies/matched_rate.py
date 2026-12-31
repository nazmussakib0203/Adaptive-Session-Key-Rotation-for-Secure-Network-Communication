"""Matched-rate control: a plain timer that rotates as often as a given adaptive policy.

If an adaptive policy does not beat this control, its benefit comes from rotating often, not from its signal.
"""

from __future__ import annotations

from rotation.policies.base import BasePolicy


class MatchedRatePolicy(BasePolicy):
    """Rotate every `period_s` seconds; the runner derives the period from another policy's mean count."""

    name = "matched_rate"

    def __init__(self, period_s: float) -> None:
        """Set the period; it must be positive."""
        super().__init__()
        if period_s <= 0:
            raise ValueError(f"period must be positive, got {period_s}")
        self.threshold = period_s

    def should_rotate(self, t: float) -> bool:
        """Rotate on a fixed grid of times, so that rounding to epochs does not lower the rate."""
        self.signal = self.key_age(t)
        return t // self.threshold > self.key_created_at // self.threshold
