"""A small progress meter for long jobs, so a slow run does not look like a hang.

On a terminal it redraws one line in place. When the output goes to a file or a pipe (for example
`nohup ... > run.log`), it writes a plain line every half minute instead, so the log stays readable.
It writes to stderr and uses nothing outside the standard library.
"""

from __future__ import annotations

import shutil
import sys
import time
from types import TracebackType
from typing import TextIO


def clock(seconds: float) -> str:
    """Format a duration as m:ss, or h:mm:ss from one hour on."""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def number(value: float) -> str:
    """Show whole numbers without decimals and everything else with one."""
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.1f}"


def speed(value: float) -> str:
    """Format a rate with about three significant digits and no exponent."""
    return f"{value:,.0f}" if value >= 100 else f"{value:.3g}"


class Progress:
    """Counts finished work and shows how far along it is, how fast, and how long is left.

    Use it as a context manager so the line is finished cleanly even when the job fails.
    """

    def __init__(self, total: float, label: str, unit: str = "runs", log_every_s: float = 30.0,
                 stream: TextIO | None = None) -> None:
        """Start the clock and show the empty meter right away."""
        self.total, self.label, self.unit = total, label, unit
        self.stream = stream if stream is not None else sys.stderr
        self.live = self.stream.isatty()
        self.log_every_s = log_every_s
        self.done = 0.0
        self.started = time.monotonic()
        self.last_shown = float("-inf")
        self.shown_done = -1.0
        self.draw(force=True)

    def __enter__(self) -> Progress:
        """Return the meter itself."""
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None,
                 trace: TracebackType | None) -> None:
        """Show the last state and end the line."""
        self.close()

    def update(self, step: float = 1) -> None:
        """Add finished work."""
        self.set(self.done + step)

    def set(self, done: float) -> None:
        """Set the finished work to an absolute value."""
        self.done = min(done, self.total) if self.total else done
        self.draw(force=self.done >= self.total and self.shown_done != self.done)

    def close(self) -> None:
        """Show the final state if it is not on screen yet, and move to a new line on a terminal."""
        if self.live or self.shown_done != self.done:
            self.draw(force=True)
        if self.live:
            self.stream.write("\n")
            self.stream.flush()

    def line(self, short: bool = False, label: str | None = None) -> str:
        """Build the text: label, count, percent, speed, time spent and time left."""
        label = self.label if label is None else label
        elapsed = time.monotonic() - self.started
        share = 100.0 * self.done / self.total if self.total else 100.0
        text = f"[{label}] {number(self.done)}/{number(self.total)} {self.unit} ({share:.0f}%)"
        if self.done > 0 and elapsed > 0:
            rate = self.done / elapsed
            if not short:
                text += f"  {speed(rate * 60)}/min"
            text += f"  {clock(elapsed)} in"
            left = (self.total - self.done) / rate
            text += ", done" if self.done >= self.total else f", ~{clock(left)} left"
        else:
            text += f"  {clock(elapsed)} in"
        return text

    def draw(self, force: bool = False) -> None:
        """Write the line, but not more often than is useful."""
        now = time.monotonic()
        wait = 0.25 if self.live else self.log_every_s
        if not force and now - self.last_shown < wait:
            return
        self.last_shown, self.shown_done = now, self.done
        text = self.line()
        if self.live:
            width = shutil.get_terminal_size().columns - 1
            if len(text) > width:
                text = self.line(short=True)
            if len(text) > width:
                keep = max(6, len(self.label) - (len(text) - width) - 3)
                text = self.line(short=True, label=self.label[:keep] + "...")
            self.stream.write("\r" + text[:width].ljust(width))
        else:
            self.stream.write(text + "\n")
        self.stream.flush()
