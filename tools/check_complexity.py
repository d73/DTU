"""Check repository-wide function ceilings with Python 3.13 and Ruff 0.17.5.

Run python tools/check_complexity.py from the checkout. Keep the baseline
sorted and only lower or remove entries as reported. A qualified name survives
line moves and distinguishes methods with the same name in different classes.
"""

import ast
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "ruff-complexity.toml"
BASELINE = ROOT / "tools" / "complexity-baseline.json"


def qualified_name(path, line):
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    names = []
    for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
        if isinstance(node, scopes) and node.lineno <= line <= node.end_lineno:
            names.append((node.lineno, node.name))
    names.sort()
    if not names or names[-1][0] != line:
        raise ValueError(f"Cannot identify function at {path}:{line}")
    return ".".join(name for _, name in names)


def measure(root):
    # Use a separate pass so nested project configs and noqa cannot hide growth.
    result = subprocess.run(
        [
            "ruff",
            "check",
            "--config",
            str(CONFIG),
            "--ignore-noqa",
            "--no-cache",
            "--output-format=json",
            ".",
        ],
        cwd=root,
        stdout=subprocess.PIPE,
        check=False,
    )
    if result.returncode not in (0, 1):
        result.check_returncode()
    scores = {}
    for diagnostic in json.loads(result.stdout):
        path = Path(diagnostic["filename"])
        line = diagnostic["location"]["row"]
        match = re.search(r"\((\d+) > 15\)$", diagnostic["message"])
        if diagnostic["code"] != "C901" or not match:
            raise ValueError(f"{path}:{line}: {diagnostic['message']}")
        key = f"{path.relative_to(root).as_posix()}:{qualified_name(path, line)}"
        if key in scores:
            raise ValueError(f"Ambiguous baseline entry: {key}")
        scores[key] = int(match[1])
    return scores


def check(root, baseline):
    scores = measure(root)
    failed = False
    for key in sorted(scores.keys() | baseline.keys()):
        limit = baseline.get(key, 15)
        if key not in scores:
            print(f"Remove {key} from baseline (absent or at most 15)")
        elif scores[key] > limit:
            print(f"{key}: C901 complexity {scores[key]} exceeds ceiling {limit}")
            failed = True
        elif scores[key] < limit:
            print(f"Lower {key} from {limit} to {scores[key]}")
    return failed


if __name__ == "__main__":
    raise SystemExit(check(ROOT, json.loads(BASELINE.read_text(encoding="utf-8"))))
