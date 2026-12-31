"""Random-rotation control: unpredictable key lifetimes with a chosen mean."""

from __future__ import annotations

import numpy as np

from rotation.policies.base import BasePolicy


class RandomRotationPolicy(BasePolicy):
    """Draw each key lifetime from an exponential distribution with mean `mean_s`.

    The exponential makes rotation times impossible to predict from history.
    """

    name = "random"

    def __init__(self, mean_s: float, rng: np.random.Generator) -> None:
        """Set the mean lifetime and draw the first one."""
        super().__init__()
        if mean_s <= 0:
            raise ValueError(f"mean must be positive, got {mean_s}")
        self.mean, self.rng = mean_s, rng
        self.threshold = float(rng.exponential(mean_s))

    def should_rotate(self, t: float) -> bool:
        """Rotate when key age reaches the drawn lifetime."""
        self.signal = self.key_age(t)
        return self.signal >= self.threshold

    def on_rotation(self, t: float) -> None:
        """Draw the next lifetime."""
        super().on_rotation(t)
        self.threshold = float(self.rng.exponential(self.mean))
