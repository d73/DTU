"""Copied as sitecustomize.py only into the direct-launch browser fixture."""

import os
import sys
import time
from pathlib import Path


def record(url):
    Path(os.environ["AICHAT_TEST_DISPATCH"]).write_text(str(time.time_ns()), "ascii")
    with Path(os.environ["AICHAT_TEST_ACTIVATIONS"]).open("a", encoding="ascii") as stream:
        stream.write(url + "\n")


def failure_fields(error):
    # The launcher prints inside its except block. Read the active traceback
    # here, before the catch converts it to exit 1 and releases the frames.
    import re

    records = []
    child = "not-spawned"
    seen = set()
    while error is not None and id(error) not in seen and len(seen) < 5:
        seen.add(id(error))
        trace = error.__traceback__
        while trace:
            frame = trace.tb_frame
            name = frame.f_code.co_name
            if name == "fresh_start":
                process = frame.f_locals.get("child")
                if process is not None:
                    code = process.poll()
                    child = "running" if code is None else str(int(code))
            if trace.tb_next is None:
                kind = type(error).__name__
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name):
                    name = "unknown"
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", kind):
                    kind = "unknown"
                records.append(f"fixture line={trace.tb_lineno} function={name} type={kind}\n")
            trace = trace.tb_next
        error = error.__cause__ if error.__cause__ is not None else error.__context__
    return f"fixture child={child}\n" + "".join(records)


class ErrorRecorder:
    def __init__(self, original):
        self.original = original

    def __getattr__(self, attr):
        return getattr(self.original, attr)

    def write(self, text):
        with Path(os.environ["AICHAT_TEST_CONSOLE"]).open("a", encoding="utf-8") as stream:
            if text == "The local aiChat server could not be started.":
                try:
                    stream.write(failure_fields(sys.exception()))
                except Exception:  # noqa: BLE001 - never mask the original controller failure.
                    stream.write("fixture child=unknown\n")
            stream.write(text)
        return self.original.write(text)


if "DTU_CHURN" in os.environ and "AICHAT_TEST_DISPATCH" in os.environ:
    import churn

    churn.controller()

os.startfile = record
sys.stderr = ErrorRecorder(sys.stderr)
