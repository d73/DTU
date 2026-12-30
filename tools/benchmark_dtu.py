"""Opt-in Windows benchmarks for aiChat storage/presence and TermGrid shell PTYs."""

import argparse
import asyncio
import platform
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "aiChat"), str(ROOT / "TermGrid")]

from aichat.server.presence import PresenceTracker
from aichat.server.store import MessageStore
from backend.pane_start import start_pane
from backend.panes import Pane


def rate(count, operation):
    start = perf_counter()
    for index in range(count):
        operation(index)
    return count / (perf_counter() - start)


def chat(count, directory):
    names = [f"agent-{i}" for i in range(count)]
    tracker = PresenceTracker()
    store = MessageStore(str(directory / str(count) / "messages.jsonl"))

    def send(i):
        store.add(names[i % count], f"{i:06d} " + "x" * 121)

    for i in range(20):
        send(i)
    writes = rate(200, send)
    reads = rate(1000, lambda _: store.get_recent(20, channel="general"))
    if len(store.get_recent(250)) != 220:
        raise RuntimeError("Missing benchmark messages")
    beats = rate(100000, lambda i: tracker.touch_presence(names[i % count]))
    snapshots = rate(2000, lambda _: tracker.capture_status_presence(names))
    if not all(
        state.online for state in tracker.capture_status_presence(names).values()
    ):
        raise RuntimeError("Missing presence")
    print(
        f"{count:3} agents | {writes:.0f} sends/s | {reads:.0f} reads/s | "
        f"{beats:.0f} heartbeats/s | {snapshots:.0f} snapshots/s",
        flush=True,
    )


# Keep the child independent of the app imports and the user's shell profile.
WRITER = """
import pathlib, sys, time
go = pathlib.Path("go")
print("READY", flush=True)
while not go.exists():
    time.sleep(0.002)
sys.stdout.write(("x"*63+"\\n")*4096)
print("FINISHED", flush=True)
"""


async def receive(queue, marker):
    output = bytearray()
    while marker not in output:
        kind, data = await queue.get()
        if kind == "bytes":
            output.extend(data)
        elif kind in {"exit", "close"}:
            raise RuntimeError(f"PTY ended before {marker!r}: {kind} {data}")
    return output


async def panes(count, directory):
    folder = directory / f"panes-{count}"
    folder.mkdir()
    (folder / "writer.py").write_text(WRITER, encoding="utf8")
    group = []
    queues = []
    for i in range(count):
        pane = Pane(
            {
                "id": str(i),
                "role": "shell",
                "title": "Benchmark",
                "cwd": str(folder),
                "command": [sys.executable, "-I", "-S", "writer.py"],
            },
            asyncio.get_running_loop(),
        )
        group.append(pane)
        queues.append(asyncio.Queue())
        pane.connections.subscribe(queues[-1])
    try:
        async with asyncio.timeout(90):
            start = perf_counter()
            results = await asyncio.gather(
                *(start_pane(p) for p in group), return_exceptions=True
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result
            await asyncio.gather(*(receive(q, b"READY") for q in queues))
            ready = perf_counter()
            (folder / "go").touch()
            outputs = await asyncio.gather(*(receive(q, b"FINISHED") for q in queues))
            elapsed = perf_counter() - ready
            if any(data.count(b"x") != 63 * 4096 for data in outputs):
                raise RuntimeError("Incomplete PTY payload")
            print(
                f"{count:3} panes  | {(ready - start) * 1000:.1f} ms to all ready | "
                f"{count * 0.25 / elapsed:.2f} MiB/s aggregate",
                flush=True,
            )
    finally:
        await asyncio.gather(*(asyncio.to_thread(pane.stop) for pane in group))
        for pane in group:
            if pane.reader:
                await asyncio.to_thread(pane.reader.join, 5)
                if pane.reader.is_alive():
                    raise RuntimeError("PTY reader failed to exit")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-pty", action="store_true", help="Run only aiChat benchmarks")
    args = parser.parse_args()
    if args.no_pty:
        print("TermGrid PTY benchmarks skipped (--no-pty).", flush=True)
    else:
        try:
            from winpty import PtyProcess  # noqa: F401 - check the same import as Pane.start
        except (ImportError, OSError):
            raise SystemExit(
                f'PTY requires pywinpty. Run & "{sys.executable}" -m pip install pywinpty==3.1.2 or use --no-pty.'
            ) from None

    print(platform.platform(), platform.python_version())
    with TemporaryDirectory(prefix="dtu-bench-") as tmp:
        for count in (1, 10, 50):
            chat(count, Path(tmp))
        if not args.no_pty:
            for count in (1, 5, 10):
                await panes(count, Path(tmp))


if __name__ == "__main__":
    asyncio.run(main())
