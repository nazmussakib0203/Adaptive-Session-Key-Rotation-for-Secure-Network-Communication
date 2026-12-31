"""Measure CPU, bytes and latency of one rotation, classical against hybrid.

Runs on the client VM against a running gateway. Regimes alternate in blocks so that slow drift of the
machine affects both alike. Writes raw samples (CSV) and a summary with medians and interquartile ranges.
A progress line is shown while it runs.
Usage: python testbed/measure.py --gateway 192.168.56.10 --repetitions 2000 --output results/testbed
"""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path

import pandas as pd
from client_agent import connect, exchange_once
from kem import KeyExchange
from wire import PORT, lab_address

from rotation.progress import Progress
from rotation.runner import Job

BLOCK = 100


def measure(gateway: str, port: int, repetitions: int, warm_up: int) -> pd.DataFrame:
    """Return one row per rotation."""
    lines = {regime: (connect(gateway, port, Job("static", regime, 0.0, 0.0, 0)), KeyExchange(regime))
             for regime in ("classical", "hybrid")}
    rows = []
    with Progress(2 * (warm_up + repetitions), "measure", "rotations") as meter:
        for channel, exchange in lines.values():
            for _ in range(warm_up):
                exchange_once(channel, exchange)
            meter.update(warm_up)
        for start in range(0, repetitions, BLOCK):
            for regime, (channel, exchange) in lines.items():
                count = min(BLOCK, repetitions - start)
                for _ in range(count):
                    rows.append({"regime": regime, **exchange_once(channel, exchange)})
                meter.update(count)
    return pd.DataFrame(rows)


def summarise(samples: pd.DataFrame) -> dict[str, dict[str, dict[str, float]]]:
    """Return median, first and third quartile of every quantity per regime."""
    names = {0.5: "median", 0.25: "q1", 0.75: "q3"}
    return {str(regime): {column: {names[q]: float(part[column].quantile(q)) for q in names}
                          for column in part.columns if column != "regime"}
            for regime, part in samples.groupby("regime")}


def main() -> int:
    """Measure, save and print the summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", type=lab_address, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--repetitions", type=int, default=2000, help="per regime, at least 1000")
    parser.add_argument("--warm-up", type=int, default=200)
    parser.add_argument("--output", type=Path, default=Path("results/testbed"))
    args = parser.parse_args()
    if args.repetitions < 1000:
        parser.error("use at least 1000 repetitions")
    samples = measure(args.gateway, args.port, args.repetitions, args.warm_up)
    args.output.mkdir(parents=True, exist_ok=True)
    samples.to_csv(args.output / "samples.csv", index=False)
    summary = {"machine": platform.processor() or platform.machine(), "repetitions": args.repetitions,
               "regimes": summarise(samples)}
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
