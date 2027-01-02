"""Aggregate one end-of-script loopback snapshot, never a background sampler."""

import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_address
from pathlib import Path
from threading import Lock

import psutil
from _support.churn import fingerprint

ROLES = ("web", "mcp", "startup-status", "cdp", "other")
STATES = ("TIME_WAIT", "ESTABLISHED")


def records(directory):
    rows = []
    for file in directory.glob("*.events"):
        for line in file.read_text("ascii").splitlines():
            stamp, event, *fields = line.split()
            rows.append((int(stamp), event, file.stem, fields))
    return sorted(rows)


def aggregate(rows):
    connections = {}
    requests = Counter()
    received = set()
    for _, event, _, fields in rows:
        if event == "accept":
            connections.setdefault(fields[0], fields[1])
        elif event == "request":
            key, role, endpoint, _ = fields
            if connections.get(key) != "startup-status":
                connections[key] = role
            received.add(key)
            requests[endpoint] += 1
    return connections, requests, received


def launcher_counts(rows, received):
    busy = {fields[0] for _, event, _, fields in rows if event == "busy"}
    launches = {}
    python = {fields[1] for _, event, _, fields in rows if event == "client"}
    active = None
    for _, event, source, fields in rows:
        if event == "controller":
            launches[source] = ["py-no-status", set(), [], 0, 0]
        elif event == "client":
            kind, key, poll, elapsed = fields
            item = launches[source]
            item[0] = kind
            if key != "-":
                item[1].add(key)
            item[2].append(int(elapsed) / 1e6)
            item[3] += int(poll)
            item[4] += int(poll) * (key in received)
        elif event == "launch":
            kind, marker = fields
            launches[marker] = [kind, set(), [], 0, 0]
            if marker not in busy:
                active = marker
        elif event == "request" and active and fields[3] == "1" and fields[0] not in python:
            # PowerShell uses a fresh HttpClient without a user-agent. The
            # checkout lock serializes successful starts, including the warm pair.
            launches[active][1].add(fields[0])
    return list(launches.values())


def summarize_launches(name, launches):
    counts = defaultdict(list)
    polls, rtts = [], []
    for kind, sockets, times, attempted, served in launches:
        counts[kind].append(len(sockets))
        if kind == "py-fresh":
            polls.append((attempted, served))
        elif kind == "py-reuse":
            print("REUSE", name, "initial_ms", round(times[0], 3),
                  "max_ms", round(max(times), 3), "over350", sum(ms > 350 for ms in times))
            rtts.extend(times)
            print("REUSE", name, "ms", ",".join(f"{ms:.3f}" for ms in times))
    for kind, sizes in counts.items():
        print("LAUNCH", name, kind, "connections", sizes)
    if rtts:
        print("REUSE", name, "max_ms", round(max(rtts), 3), "over350", sum(ms > 350 for ms in rtts))
    if polls:
        print("POLL", name, "attempted/served", polls, "total", sum(a for a, _ in polls))
    return sum(s for _, s in polls)


def snapshot(table):
    # Store only join keys. A script still running at this boundary can own
    # sockets here, so resolve roles after all scripts have finished.
    pairs = []
    seen = set()
    for row in table:
        if row.status not in STATES or not row.raddr:
            continue
        if not all(ip_address(addr.ip).is_loopback for addr in (row.laddr, row.raddr)):
            continue
        left, right = row.laddr.port, row.raddr.port
        pair = (row.family, min(left, right), max(left, right), row.status)
        if pair in seen:
            continue
        seen.add(pair)
        pairs.append((row.status, fingerprint(left, right), fingerprint(right, left)))
    return pairs


def classify(pairs, known):
    counts = Counter()
    for state, left, right in pairs:
        counts[state, known.get(left, known.get(right, "other"))] += 1
    return counts


def vector(counts, state):
    return ",".join(str(counts[state, role]) for role in ROLES)


class Report:
    def __init__(self):
        self.known = {}
        self.snapshots = []
        self.totals = Counter()
        self.polls = self.requests = 0
        self.lock = Lock()

    def finish(self, script, directory):
        with self.lock:
            pairs = snapshot(psutil.net_connections(kind="tcp"))
            rows = records(directory)
            connections, requests, received = aggregate(rows)
            self.known.update(connections)
            self.snapshots.append((script, pairs, len(connections), requests))
            if requests["status"] or requests["reserve"]:
                print("STATUS", script, "reads", requests["status"], "reserves", requests["reserve"])
            self.totals[script] = len(connections)
            self.requests += requests.total()
            launches = launcher_counts(rows, received)
            self.polls += summarize_launches(script, launches)
            keys = {key: kind for kind, sockets, *_ in launches for key in sockets}
            by_path = Counter(keys.get(fields[0], "other") for _, event, _, fields in rows
                              if event == "request" and fields[2] == "status")
            if by_path:
                print("READS", script, dict(by_path))
            if requests:
                print("COUNTS", script, ",".join(f"{k}={n}" for k, n in sorted(requests.items())), flush=True)

    def report(self):
        previous = None
        for script, pairs, total, requests in self.snapshots:
            current = classify(pairs, self.known)
            change = current.copy()
            if previous is not None:
                change.subtract(previous)
            top = ",".join(f"{key}={value}" for key, value in requests.most_common(3))
            print("END", script, vector(current, STATES[0]), vector(current, STATES[1]),
                  vector(change, STATES[0]) if previous is not None else "-",
                  vector(change, STATES[1]) if previous is not None else "-",
                  total, requests.total(), top or "-")
            previous = current


def measure_suite(scripts, chromium, run):
    report = Report()

    def measured(script):
        with tempfile.TemporaryDirectory(prefix="counts-") as directory:
            passed = run(script, chromium, Path(directory))
            report.finish(script.stem, Path(directory))
            return passed

    print("END script TW EST deltaTW deltaEST connections requests top", ROLES)
    with ThreadPoolExecutor(max_workers=4) as pool:
        passed = sum(pool.map(measured, scripts))
    report.report()
    print("TOP", report.totals.most_common(3))
    print("TOTAL connections", report.totals.total(), "requests", report.requests, "fresh-polls-served", report.polls)
    print(f"Chromium: {passed}/{len(scripts)} passed")
    return int(passed != len(scripts))
