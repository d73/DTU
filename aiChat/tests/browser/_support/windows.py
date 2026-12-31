"""Load the Windows test dependencies before dispatching fixtures."""

try:
    import win32api
    import win32event
    import win32job
    import win32process
    import winerror
except ImportError as exc:
    raise ImportError(
        "Windows fixtures require pywin32. From aiChat run python -m pip install -r tests/requirements.txt"
    ) from exc

__all__ = ["win32api", "win32event", "win32job", "win32process", "winerror"]
