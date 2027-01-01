"""Sample hosted loopback connections by fixture. Never log socket addresses."""
from collections import Counter, defaultdict
from contextlib import contextmanager
from threading import Event, Lock, Thread
from time import perf_counter


def connections(rows):
    """Collapse the two ends of one IPv4 loopback connection into one observation."""
    pairs = defaultdict(list)
    listeners = {}
    for row in rows:
        if row.status == "LISTEN" and row.laddr.ip in {"0.0.0.0", "127.0.0.1"}:
            listeners[row.laddr.port] = row.pid
        elif row.raddr and row.laddr.ip == row.raddr.ip == "127.0.0.1":
            pair = tuple(sorted((row.laddr.port, row.raddr.port)))
            pairs[pair].append(row)
    return pairs, listeners


class Churn:
    def __init__(self):
        self.previous = {}
        self.totals = defaultdict(Counter)
        self.peaks = defaultdict(Counter)
        self.pids = defaultdict(set)
        self.samples = Counter()
        self.unassigned = 0

    def observe(self, rows, owners, extra):
        pairs, listeners = connections(rows)
        current = {}
        states = defaultdict(Counter)
        for pair, ends in pairs.items():
            # Windows normally reports PID 0 in TIME_WAIT. Prefer a live endpoint,
            # then an earlier observation. Only infer from a listener for NEW pairs.
            direct = {row.pid for row in ends if row.pid in owners}
            name = next((owners[pid] for pid in direct), None)
            if not name and pair in self.previous:
                name = self.previous[pair]
            elif not name:
                name = self.infer(pair, listeners, owners, extra)
            current[pair] = name
            if not name:
                self.unassigned += pair not in self.previous
                continue
            self.pids[name].update(direct)
            if self.previous.get(pair) != name:
                self.totals[name]["new"] += 1
                if not direct:
                    self.totals[name]["inferred"] += 1
            for state in {row.status for row in ends}:
                states[name][state] += 1
        self.previous = current
        for name in set(owners.values()):
            self.samples[name] += 1
            self.peaks[name] |= states[name]

    def infer(self, pair, listeners, owners, extra):
        for port in pair:
            pid = listeners.get(port)
            name = owners.get(pid) or extra.get(port)
            if name and pid:
                self.pids[name].add(pid)
                return name
        return None

    def report(self):
        print(f"Loopback unattributed pairs (including initial snapshot)={self.unassigned}")
        for name in sorted(self.samples, key=lambda key: -self.totals[key]["new"]):
            peak = self.peaks[name]
            totals = self.totals[name]
            print(f"Loopback {name} samples={self.samples[name]} new={totals['new']} "
                  f"inferred={totals['inferred']} peak_TIME_WAIT={peak['TIME_WAIT']} "
                  f"peak_ESTABLISHED={peak['ESTABLISHED']} owners={sorted(self.pids[name])[:20]}")


class Monitor:
    def __init__(self):
        self.active = {}
        self.lock = Lock()
        self.stop = Event()
        self.churn = Churn()
        self.samples = 0
        self.total_ms = self.max_ms = 0.0

    @contextmanager
    def track(self, name, pid, port=None):
        with self.lock:
            self.active[name] = (pid, port)
        try:
            yield
        finally:
            with self.lock:
                del self.active[name]

    @staticmethod
    def report_controller(work):
        try:
            for path in sorted(work.glob("*/console-*.tcp")):
                other, fresh = map(int, path.read_text("ascii").split())
                print(f"Controller status connects: fixture={path.parent.name} fresh_start={fresh} other={other}")
        except (OSError, ValueError):
            print("Controller counts unavailable")

    def monitor(self):
        try:
            import psutil

            while not self.stop.is_set():
                started = perf_counter()
                with self.lock:
                    active = self.active.copy()
                owners = {}
                extra = {}
                for name, (pid, port) in active.items():
                    owners[pid] = name
                    if port:
                        extra[port] = name
                    try:
                        for child in psutil.Process(pid).children(recursive=True):
                            owners[child.pid] = name
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                self.churn.observe(psutil.net_connections(kind="tcp4"), owners, extra)
                cost = (perf_counter() - started) * 1000
                self.samples += 1
                self.total_ms += cost
                self.max_ms = max(self.max_ms, cost)
                self.stop.wait(0.5)
        except Exception as exc:  # noqa: BLE001 - diagnostics cannot fail a browser test
            print("Loopback diagnostics unavailable:", type(exc).__name__)

    @contextmanager
    def running(self):
        thread = Thread(target=self.monitor, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.stop.set()
            thread.join()
            if self.samples:
                print(f"Loopback monitor samples={self.samples} mean_ms={self.total_ms / self.samples:.3f} "
                      f"max_ms={self.max_ms:.3f}")
            self.churn.report()
