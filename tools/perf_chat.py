"""Isolated aiChat latency workload and server-side probes."""

import asyncio
import json
import sys
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter, sleep

CHAT = Path(__file__).resolve().parents[1] / "aiChat"
sys.path[:0] = [str(CHAT), str(CHAT / "tests/parity")]
from http_ws_fixtures import _serve, web_server, web_socket


def serve(folder):
    import psutil

    process = psutil.Process()
    samples = []
    names = json.loads((folder / "names.json").read_text())

    def on_loop(room, bridge):
        # Repeated synthetic agent messages would otherwise trip the loop guard.
        room.router.max_hops = 100000
        loop = asyncio.get_running_loop()

        def probe(due, tick):
            now = perf_counter()
            rss = None
            if tick % 10 == 0:
                rss = process.memory_info().rss / 2**20
                for name in names:
                    bridge.presence.touch_presence(name)
            samples.append((now, max(0, now - due) * 1000, rss))
            loop.call_later(0.1, probe, perf_counter() + 0.1, tick + 1)

        probe(perf_counter(), 0)

    _serve(folder, on_loop=on_loop)
    (folder / "samples.json").write_text(json.dumps(samples))


def wait_frame(ws, kind, message_id=None):
    deadline = perf_counter() + 5
    while (remaining := deadline - perf_counter()) > 0:
        frame = json.loads(ws.recv(timeout=remaining))
        if frame["type"] == kind and (
            message_id is None or frame["data"]["id"] == message_id
        ):
            return
    raise TimeoutError(kind)


def wait_wakes(queues, text):
    deadline = perf_counter() + 5
    for queue in queues:
        while perf_counter() < deadline:
            path = next(queue.glob("*.json"), None)
            if path:
                # A Windows rename may still hold the published path briefly.
                try:
                    payload = json.loads(path.read_text(encoding="utf8"))
                    if not payload["text"].endswith(text):
                        raise RuntimeError("Unexpected wake")
                    path.unlink()
                except PermissionError:
                    sleep(0.001)
                    continue
                break
            sleep(0.001)
        else:
            raise TimeoutError("Missing wake")


def elapsed(start):
    return (perf_counter() - start) * 1000


def cycle(http, clients, queues, history, index, record):
    for kind, prefix, targets in (
        ("plain", "", []),
        ("mention", "@peer0 ", queues[:1]),
        ("all", "@all ", queues),
    ):
        text = f"{prefix}sample {index}".ljust(128, "x")
        start = perf_counter()
        response = http.post("/api/send", json={"text": text}).raise_for_status()
        record("post_" + kind, elapsed(start))
        message_id = response.json()["id"]
        for ws in clients:
            wait_frame(ws, "message", message_id)
        if kind == "plain":
            record("broadcast", elapsed(start))
        if targets:
            wait_wakes(targets, text)
            record("delivery_" + kind, elapsed(start))

    start = perf_counter()
    http.get("/api/status").raise_for_status()
    record("status", elapsed(start))
    start = perf_counter()
    response = http.get(
        "/api/messages", params={"channel": "history", "limit": history}
    ).raise_for_status()
    record("history", elapsed(start))
    if len(response.json()) != history:
        raise RuntimeError("History size mismatch")


def chat(folder, args, record):
    names = ["writer", *(f"peer{i}" for i in range(args.agents))]
    (folder / "names.json").write_text(json.dumps(names))
    with (
        web_server(folder, script=Path(__file__).resolve()) as http,
        ExitStack() as stack,
    ):
        roster = [
            http.post("/api/register", json={"base": "codex", "name": name})
            .raise_for_status()
            .json()
            for name in names
        ]
        if [row["name"] for row in roster] != names:
            raise RuntimeError("Unexpected registrations")
        queues = [
            folder / "data/identity_triggers" / row["identity_id"] for row in roster[1:]
        ]
        http.headers["Authorization"] = "Bearer " + roster[0]["token"]
        for i in range(args.history):
            http.post(
                "/api/send", json={"text": str(i).ljust(128, "x"), "channel": "history"}
            ).raise_for_status()
        clients = [stack.enter_context(web_socket(http)) for _ in range(args.clients)]
        for ws in clients:
            wait_frame(ws, "history_complete")
        cycle(http, clients, queues, args.history, -1, lambda *_: None)
        start = perf_counter()
        index = 0
        while perf_counter() - start < args.seconds:
            cycle(http, clients, queues, args.history, index, record)
            index += 1
            sleep(max(0, min(start + args.seconds, start + index * 2) - perf_counter()))
        end = perf_counter()
    for timestamp, lag, rss in json.loads((folder / "samples.json").read_text()):
        if start <= timestamp <= end:
            record("lag", lag)
            if rss is not None:
                record("rss_mib", rss)


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
