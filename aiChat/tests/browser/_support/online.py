"""Renew disposable agents while browser actions run."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from traceback import extract_tb

from agent_pill_order import heartbeat


@contextmanager
def keep_online(url, capture=None):
    # Registration can expire during a slow picker action, before the next step.
    agents = []
    stop = Event()

    def refresh():
        while not stop.wait(3):
            for agent in agents.copy():
                if stop.is_set():
                    return
                try:
                    heartbeat(url, agent)
                except Exception:
                    if capture is not None:
                        capture()
                    raise

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(refresh)
        primary = None
        try:
            yield agents.append
        except BaseException as exc:
            primary = exc
            if capture is not None:
                capture()
            raise
        finally:
            stop.set()
            try:
                worker.result()
            except Exception as heartbeat_error:
                if primary is None:
                    raise
                frames = extract_tb(heartbeat_error.__traceback__, limit=-10)
                stack = " -> ".join(f"{frame.name}:{frame.lineno}" for frame in frames)
                primary.add_note(f"Concurrent heartbeat failed: {type(heartbeat_error).__name__} in {stack}")
