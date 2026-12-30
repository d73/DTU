"""Wait for persistent Chromium profiles to be released on Windows."""

import os
import time
from contextlib import ExitStack, contextmanager
from tempfile import TemporaryDirectory


@contextmanager
def profile_directory(**options):
    finished = False
    try:
        with TemporaryDirectory(**options) as directory:
            yield directory
            finished = True
    except PermissionError as error:
        if finished and getattr(error, "winerror", None) == 32:
            error.add_note("No captured Chromium process was alive when profile cleanup began.")
        raise


def close_profile(context):
    if os.name != "nt":
        context.close()
        return

    import _winapi

    # A renderer or GPU process can hold Default/chrome_debug.log beyond close().
    # Pin the processes by handle while this browser's CDP session still exists.
    handles = {}
    with ExitStack() as stack:
        try:
            session = context.browser.new_browser_cdp_session()
            for process in session.send("SystemInfo.getProcessInfo")["processInfo"]:
                pid = process["id"]
                try:
                    handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
                except OSError as error:
                    if error.winerror == 87:  # ERROR_INVALID_PARAMETER: PID already exited
                        continue
                    raise
                stack.callback(_winapi.CloseHandle, handle)
                handles[pid] = handle
        finally:
            context.close()

        # Share the fixture's eight-second process teardown budget across all PIDs.
        deadline = time.monotonic() + 8
        for handle in handles.values():
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            _winapi.WaitForSingleObject(handle, remaining)
        alive = [pid for pid, handle in handles.items()
                 if _winapi.WaitForSingleObject(handle, 0) != _winapi.WAIT_OBJECT_0]
        if alive:
            raise TimeoutError(f"Chromium processes still alive after profile close: {alive}")
