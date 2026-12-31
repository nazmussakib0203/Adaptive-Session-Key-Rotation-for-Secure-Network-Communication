"""Operator console: step through one simulated session and watch policy, gateway and attacker.

For demonstration only. Reported results come from the automated grid, never from this console. It imports
the simulator and the adversary's own action functions, so no simulation logic is repeated here.
Start it with `make console`; it listens on localhost only.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from rotation.adversary import Move, Situation  # noqa: E402
from rotation.runner import Job, prepare, read_seeds  # noqa: E402

POLICIES = {"bbkr": "BBKR", "tre": "TRE", "calis": "CALIS", "rocket": "ROCKET", "static": "Static 24 h",
            "hardened": "BBKR hardened", "hardened_rocket": "ROCKET hardened"}
REGIMES = {"classical": "X25519", "hybrid": "X25519MLKEM768"}
HORIZON_S = 2 * 86400  # two simulated days keep a full run under three seconds
ACCENT, SHADE, INK = "#257de0", "#f3d2c1", "#666666"


@dataclass
class ManualControl:
    """What the person at the console tells the attacker to do."""

    enabled: bool = False
    action: str = "mimic"
    stealth: float = 0.5


@dataclass
class DemoRun:
    """One steppable session together with everything the three views need to show.

    `rows` holds one record per epoch, `events` one per noteworthy moment. Every record of the attacker
    carries `source`, either "automatic" or "manual".
    """

    job: Job
    min_throughput: float = 0.07
    manual: ManualControl = field(default_factory=ManualControl)
    rows: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Build the session and listen to it without changing its behaviour."""
        self.session = prepare(self.job)
        self.adversary = self.session.adversary
        self.adversary.min_throughput = self.min_throughput
        self._automatic = self.adversary.act
        self.adversary.act = self._act
        self.session.trace_hook = self._record
        self.session.keys.listeners.append(self._rotated)
        self._move = Move()
        self._source = "automatic"
        self._was_compromised = self._was_visible = False
        self._last_refusal = ""

    @property
    def now(self) -> float:
        """Return the simulated time in seconds."""
        return float(self.session.env.now)

    @property
    def finished(self) -> bool:
        """Say whether the simulated horizon has been reached."""
        return len(self.rows) >= self.session.model.trace.epochs

    def _act(self, now: float, visible: bool, compromised_at: float | None) -> Move:
        """Let the person or the automated attacker choose; both use Adversary.attempt."""
        if self.manual.enabled:
            self.adversary.epoch_index += 1
            if compromised_at is not None:
                self.adversary.held_since = compromised_at
            situation = Situation(now, visible, compromised_at, self.manual.stealth,
                                  self.adversary.influence, self.adversary.epoch_index)
            self._move, self._source = self.adversary.attempt(self.manual.action, situation), "manual"
        else:
            self._move, self._source = self._automatic(now, visible, compromised_at), "automatic"
        return self._move

    def _event(self, kind: str, detail: str = "", source: str = "simulation") -> None:
        """Append one entry to the event list."""
        self.events.append({"time_s": self.now, "event": kind, "detail": detail, "source": source})

    def _rotated(self, rotation: Any) -> None:
        """Record a completed rotation and whether it removed the attacker."""
        effect = "removed the attacker" if rotation.compromised else "false alarm or scheduled"
        self._event("rotation", f"{effect}, {1000 * rotation.latency:.1f} ms")

    def _record(self, now: float, sample: Any, session: Any) -> None:
        """Store one epoch for the charts and note state changes as events."""
        compromised, visible = session.compromised_at is not None, now >= session.visible_from
        if compromised and not self._was_compromised:
            self._event("compromise", "session key stolen")
        if visible and not self._was_visible:
            self._event("attacker active", "attack becomes visible in telemetry")
        self._was_compromised, self._was_visible = compromised, visible
        # The same refusal repeats every epoch, so only a change of refusal is an event.
        refusal = "" if self._move.allowed else f"{self._move.action}: {self._move.reason}"
        if refusal and refusal != self._last_refusal:
            self._event("action refused", refusal, self._source)
        self._last_refusal = refusal
        keys, policy = session.keys, session.policy
        rate = len(keys.rotations) / now
        self.rows.append({
            "time_s": now, "signal": float(policy.signal), "threshold": float(policy.threshold),
            "key_age_s": keys.age(), "bytes_encrypted": keys.bytes_encrypted, "compromised": compromised,
            "visible": visible, "action": self._move.action, "allowed": self._move.allowed,
            "throughput": self._move.throughput, "hide": float(pd.Series(self._move.hide).mean()),
            "source": self._source, "load": keys.load.utilisation(rate), "entropy": sample.entropy,
            "payload": sample.payload, "records": sample.records})

    def advance(self, seconds: float) -> None:
        """Move the simulation forward by `seconds`, but not past its horizon."""
        end = self.session.model.trace.epochs * self.session.model.trace.epoch_s
        target = min(self.now + seconds, end + 1.0)
        if target > self.now:
            self.session.env.run(until=target)

    def advance_to_event(self) -> None:
        """Move forward until something noteworthy happens or the run ends."""
        known = len(self.events)
        while len(self.events) == known and not self.finished:
            self.advance(self.session.model.trace.epoch_s)

    def table(self, window_s: float) -> pd.DataFrame:
        """Return the epochs of the last `window_s` seconds, thinned to at most 1,500 rows."""
        epochs = int(window_s / self.session.model.trace.epoch_s)
        recent = self.rows[-epochs:]
        return pd.DataFrame(recent[:: max(1, len(recent) // 1500)])

    def exposure_windows(self) -> pd.DataFrame:
        """Return start and end of every period in which the attacker held a valid key."""
        spans = [{"start_s": e.start, "end_s": e.start + e.duration} for e in self.session.exposures]
        if self.session.compromised_at is not None:
            spans.append({"start_s": self.session.compromised_at, "end_s": self.now})
        return pd.DataFrame(spans, columns=["start_s", "end_s"])


def timeline(run: DemoRun, columns: dict[str, str], title: str, window_s: float,
             attack: bool = False) -> Any:
    """Draw one or two columns over time, with exposure shaded and rotations as vertical lines.

    With attack=True the values are averaged over short intervals, because bursts of a single epoch would
    otherwise fill the chart, and time without a stolen key is left empty.
    """
    data = run.table(window_s)
    data["hours"] = data.time_s / 3600.0
    first, last = float(data.hours.min()), float(data.hours.max())
    if attack:
        data.loc[~data.compromised, list(columns)] = float("nan")
        group = pd.cut(data.hours, 150, labels=False) if len(data) > 150 else data.index
        data = data.groupby(group)[["hours", *columns]].mean()

    def x(name: str) -> alt.X:
        # Every layer gets the same clamped range; otherwise old rotations would stretch the axis.
        return alt.X(f"{name}:Q", title="Simulated time (h)",
                     scale=alt.Scale(domain=[first, max(last, first + 0.01)], clamp=True, nice=False))

    layers = []
    spans = run.exposure_windows() / 3600.0
    spans = spans[spans.end_s > first]
    if len(spans):
        layers.append(alt.Chart(spans).mark_rect(color=SHADE, opacity=0.6).encode(
            x=x("start_s"), x2="end_s:Q"))
    rotations = pd.DataFrame({"at": [r.end / 3600.0 for r in run.session.keys.rotations
                                     if r.end / 3600.0 >= first]})
    if len(rotations):
        layers.append(alt.Chart(rotations).mark_rule(color=INK, strokeDash=[3, 3]).encode(x=x("at")))
    long = data.melt("hours", list(columns), "series", "value").replace({"series": columns})
    height = alt.Scale(domain=[0, 1]) if attack else alt.Scale(zero=False)
    layers.append(alt.Chart(long).mark_line(strokeWidth=2).encode(
        x=x("hours"), y=alt.Y("value:Q", title=title, scale=height),
        color=alt.Color("series:N", scale=alt.Scale(domain=list(columns.values()), range=[ACCENT, INK]),
                        legend=alt.Legend(title=None, orient="top") if len(columns) > 1 else None),
        tooltip=["hours:Q", "series:N", "value:Q"]))
    return alt.layer(*layers).properties(height=280)


def show_run(run: DemoRun, window_s: float) -> None:
    """Show the client, gateway and adversary views of one run."""
    last, cost = run.rows[-1], run.session.keys.cost
    st.subheader(f"{POLICIES[run.job.policy]}, {REGIMES[run.job.regime]}")
    if last["compromised"]:
        st.warning("The attacker holds the current key.")
    else:
        st.success("The current key is not compromised.")
    client, gateway, adversary, events = st.tabs(["Client", "Gateway", "Adversary", "Events"])
    with client:
        a, b, c = st.columns(3)
        a.metric("Key age", f"{last['key_age_s'] / 60:.1f} min")
        b.metric("Encrypted with this key", f"{last['bytes_encrypted'] / 1024:.0f} KiB")
        c.metric("Cost per rotation",
                 f"{1000 * cost.client_cpu_s:.2f} ms", f"{cost.bytes_up + cost.bytes_down} B", "off",
                 delta_arrow="off")
        st.altair_chart(timeline(run, {"key_age_s": "Key age"}, "Key age (s)", window_s))
        st.altair_chart(timeline(run, {"entropy": "Entropy"}, "Payload entropy (bits/byte)", window_s))
    with gateway:
        a, b, c = st.columns(3)
        rotations = run.session.keys.rotations
        a.metric("Rotations", len(rotations))
        b.metric("Last rotation latency", f"{1000 * rotations[-1].latency:.1f} ms" if rotations else "none")
        c.metric("Gateway load from all sessions", f"{last['load']:.2%}")
        st.altair_chart(timeline(run, {"signal": "Signal", "threshold": "Threshold"}, "Policy signal",
                                 window_s))
        st.caption("Shaded: attacker holds a valid key. Dashed lines: rotations.")
    with adversary:
        a, b, c = st.columns(3)
        a.metric("Action", last["action"], last["source"], "off", delta_arrow="off")
        b.metric("Attack speed left", f"{last['throughput']:.0%}")
        c.metric("Lowest speed accepted", f"{run.min_throughput:.0%}")
        if not last["allowed"]:
            st.error("Action refused: it would break the stealth budget.")
        st.altair_chart(timeline(run, {"hide": "Signature hidden", "throughput": "Attack speed left"},
                                 "Share", window_s, attack=True))
        st.caption("Empty: no stolen key. The attacker sees only past rotations and whether they removed it. "
                   "Manual orders take effect with the next step.")
    with events:
        table = pd.DataFrame(run.events, columns=["time_s", "event", "detail", "source"])
        table.insert(0, "hour", (table.pop("time_s") / 3600.0).round(3))
        st.dataframe(table.iloc[::-1], hide_index=True)


def show_results() -> None:
    """Show the precomputed tables and figures of the full grid."""
    tables, figures = ROOT / "results" / "tables", ROOT / "results" / "figures"
    if not tables.exists():
        st.info("No results yet. Run `make results` first.")
        return
    st.caption("From the full grid on TEST seeds. Nothing here is recomputed.")
    for title, table, figure in (
            ("Exposure against cost", "rq1_rq2_policy_summary", "pareto"),
            ("Rank agreement between regimes", "rq2_rank_summary", None),
            ("Against a timer with the same rate", "rq1_controls", "matched_rate"),
            ("Hardened BBKR (exploratory)", "rq3_summary", "rq3"),
            ("Hardened ROCKET (exploratory)", "rq3_rocket_summary", "rq3_rocket")):
        path = tables / f"{table}.csv"
        if not path.exists():
            continue
        st.subheader(title)
        if figure and (figures / f"{figure}.png").exists():
            st.image(str(figures / f"{figure}.png"))
        st.dataframe(pd.read_csv(path), hide_index=True)


def sidebar() -> tuple[tuple[Any, ...], ManualControl, float]:
    """Draw the controls; return the run settings, the manual orders and the visible time window."""
    with st.sidebar:
        policies = st.multiselect("Policies, side by side", list(POLICIES), ["bbkr"], max_selections=2,
                                  format_func=POLICIES.__getitem__)
        regime = st.radio("Key exchange", list(REGIMES), format_func=REGIMES.__getitem__)
        influence = st.slider("Share of telemetry the attacker influences", 0.0, 1.0, 0.5, 0.05)
        lag = st.slider("Attacker's response lag (min)", 0, 60, 5)
        floor = st.slider("Lowest attack speed the attacker accepts", 0.07, 1.0, 0.07, 0.01,
                          help="The stealth budget. Hiding costs speed, up to 93 %.")
        sessions = st.select_slider("Sessions on the gateway", [1, 1000, 10_000, 400_000, 1_600_000], 10_000)
        seed = st.selectbox("Seed", read_seeds("tune"))
        window = st.slider("Visible window (h)", 1, 48, 6)
        st.divider()
        manual = ManualControl(st.toggle("Manual red-team mode"))
        if manual.enabled:
            manual.action = st.selectbox("Action", ["mimic", "pulse", "baseline_drift", "poison_threshold",
                                                    "flatten_content", "steer_conditions",
                                                    "induce_rotation"])
            manual.stealth = st.slider("Stealth", 0.0, 1.0, 0.5, 0.05)
            st.caption("Uses the automated attacker's own action code. The response lag does not apply.")
    return (tuple(policies), regime, influence, lag * 60.0, floor, sessions, seed), manual, window * 3600.0


def main() -> None:
    """Draw the page. The runs live in session state, so that buttons advance them step by step."""
    st.set_page_config(page_title="Key rotation console", layout="wide")
    st.title("Key rotation console")
    settings, manual, window = sidebar()
    policies, regime, influence, lag, floor, sessions, seed = settings
    live, results = st.tabs(["Single run", "Grid results"])
    with results:
        show_results()
    with live:
        st.caption("Illustrative single run; see the full grid for claims.")
        if not policies:
            st.info("Choose at least one policy.")
            return
        a, b, c, d = st.columns(4)
        restart = a.button("Restart", width="stretch")
        if restart or st.session_state.get("settings") != settings:
            changes = {"simulation.horizon_s": HORIZON_S, "load.sessions": sessions}
            st.session_state.runs = [DemoRun(Job(p, regime, influence, lag, seed, overrides=changes), floor)
                                     for p in policies]
            st.session_state.settings = settings
            for run in st.session_state.runs:
                run.advance(60.0)
        seconds = b.number_input("Seconds", 5, HORIZON_S, 600, 5, label_visibility="collapsed")
        step = c.button(f"Advance {seconds} s", width="stretch")
        event = d.button("Advance to next event", width="stretch", type="primary")
        for run in st.session_state.runs:
            run.manual = manual
            if step:
                run.advance(seconds)
        if event:
            # The first run finds the event; the others follow to the same moment.
            first, *others = st.session_state.runs
            first.advance_to_event()
            for run in others:
                run.advance(first.now - run.now)
        for column, run in zip(st.columns(len(policies)), st.session_state.runs, strict=True):
            with column:
                show_run(run, window)


if __name__ == "__main__":
    main()
