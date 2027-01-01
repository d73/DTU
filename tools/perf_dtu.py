"""Opt-in DTU latency measurements. See perf_dtu.md."""

import argparse
import json
import math
import os
import platform
import subprocess
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


# Proposed p95 review thresholds in ms except for the server working set.
BUDGETS = {
    "post_plain": 20,
    "post_mention": 20,
    "post_all": 20,
    "delivery_mention": 50,
    "delivery_all": 100,
    "broadcast": 30,
    "status": 10,
    "history": 50,
    "lag": 20,
    "rss_mib": 128,
    "layout": 20,
    "spawn": 250,
    "workspaces_handler": 5,
    "workspaces_return": 25,
    "workspaces_finished": 50,
    "inbox_handler": 5,
    "inbox_return": 25,
    "inbox_finished": 50,
}


def summarize(values):
    ordered = sorted(values)
    return {
        "n": len(values),
        "p50": ordered[math.ceil(len(values) * 0.50) - 1],
        "p95": ordered[math.ceil(len(values) * 0.95) - 1],
        "max": ordered[-1],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component", choices=["chat", "grid", "both"], default="both")
    parser.add_argument("--scratch", type=Path, required=True)
    parameters = (
        ("seconds", 600, 2, 600),
        ("history", 500, 1, 2000),
        ("agents", 5, 1, 20),
        ("clients", 4, 1, 20),
        ("samples", 30, 1, 100),
    )
    for name, default, minimum, maximum in parameters:
        parser.add_argument(
            "--" + name,
            type=int,
            default=default,
            help=f"{minimum} to {maximum} (default {default})",
        )

    args = parser.parse_args()
    for name, _, minimum, maximum in parameters:
        if not minimum <= getattr(args, name) <= maximum:
            parser.error(f"{name} must be between {minimum} and {maximum}")
    metadata = {
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip(),
        "os": platform.platform(),
        "cpu": platform.processor(),
        "logical": os.cpu_count(),
        "python": platform.python_version(),
        "parameters": {k: v for k, v in vars(args).items() if k != "scratch"},
    }

    results = defaultdict(list)

    def record(key, value):
        results[key].append(value)

    with TemporaryDirectory(dir=args.scratch.resolve()) as directory:
        folder = Path(directory)
        if args.component != "grid":
            from perf_chat import chat

            chat(folder, args, record)
            for key in ("rss_mib", "lag"):
                if not results[key]:
                    raise RuntimeError(f"Missing {key} samples")
            metadata["rss_first_last"] = [results["rss_mib"][0], results["rss_mib"][-1]]
        if args.component != "chat":
            from perf_grid import grid

            grid(folder, args.samples, record)
    metrics = {}
    for key, values in results.items():
        row = summarize(values)
        metrics[key] = {
            **row,
            "budget": BUDGETS[key],
            "over": row["p95"] > BUDGETS[key],
        }
    print(json.dumps({**metadata, "metrics": metrics}, indent=2))


if __name__ == "__main__":
    main()
