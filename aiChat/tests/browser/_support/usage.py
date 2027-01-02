"""Isolate usage refreshes in disposable aiChat server processes only."""

import os
import runpy
import sys
from contextlib import contextmanager
from pathlib import Path

MARKER = "forbidden-usage.log"
PROVIDERS = ("claude", "codex", "antigravity")


def measurement_env(env, directory):
    if directory:
        return dict(env or os.environ, DTU_CHURN=str(directory))
    return env


def check_guard(directory):
    marker = directory / MARKER
    if marker.exists():
        raise AssertionError(f"Forbidden usage operations: {marker.read_text('ascii').splitlines()}")


@contextmanager
def checked(directory):
    try:
        yield
    except BaseException as original:
        try:
            check_guard(directory)
        except (AssertionError, OSError) as exc:
            original.add_note(str(exc))
        raise
    else:
        check_guard(directory)


def prepare_launcher(root):
    # Keep scripts/run.py as the real controller's absolute command-line target.
    script = root / "scripts/run.py"
    if "DTU_CHURN" in os.environ:
        script.with_name("churn.py").write_bytes(Path(__file__).with_name("churn.py").read_bytes())
    script.with_name("_fixture_usage.py").write_bytes(Path(__file__).read_bytes())
    script.write_bytes(b"import _fixture_usage\n" + script.read_bytes())


def install_guards(directory):
    marker = directory / MARKER

    def block(operation):
        with marker.open("a", encoding="ascii") as stream:
            stream.write(operation + "\n")
        raise AssertionError(f"Forbidden usage operation: {operation}")

    def audit(event, args):
        if event == "open" and isinstance(args[0], (str, bytes)):
            path = os.path.normcase(os.path.abspath(os.fsdecode(args[0])))
            if path.removeprefix("\\\\?\\").startswith("c:\\temp\\ai-usage-data\\"):
                block("cache.open")
        elif (event == "subprocess.Popen" and args[0] and "set-ai-usage" in args[1]
              and os.path.basename(os.fsdecode(args[0])).lower() == "daemon.exe"):
            block("daemon.set-ai-usage")

    sys.addaudithook(audit)
    return block


def install(root, directory):
    if "DTU_CHURN" in os.environ:
        runpy.run_path(str(Path(__file__).with_name("churn.py")))["server"]()
    block = install_guards(directory)
    package = root / "aichat/server"
    modules = ("ai_usage.py", "ai_usage_probes.py", "ai_usage_dlbd.py", "web_routes/ai_usage.py")
    present = [name for name in modules if (package / name).is_file()]
    app = package / "app.py"
    source = app.read_text("utf-8") if app.exists() else ""
    if not present and "ai_usage" not in source:  # Pre-usage releases and minimal teardown servers.
        return
    if len(present) != len(modules):
        raise RuntimeError(f"Incomplete usage modules: {present}")
    for binding in (
        "from aichat.server.ai_usage_probes import PROBES as USAGE_PROBES",
        "from aichat.server.ai_usage_dlbd import UsageStore",
        "UsageCoordinator(USAGE_PROBES, store=UsageStore())",
    ):
        if source.count(binding) != 1:
            raise RuntimeError(f"Unexpected usage wiring: {binding}")

    sys.path.insert(0, str(root))
    try:
        from aichat.server import ai_usage_dlbd, ai_usage_probes
    finally:
        sys.path.pop(0)
    if "aichat.server.app" in sys.modules or set(ai_usage_probes.PROBES) != set(PROVIDERS):
        raise RuntimeError("Unexpected usage imports or providers")
    for module, name in ((ai_usage_probes, "_run"), (ai_usage_dlbd.UsageStore, "read"),
                         (ai_usage_dlbd.UsageStore, "report")):
        if not callable(getattr(module, name, None)):
            raise TypeError(f"Missing usage guard target: {name}")
        setattr(module, name, lambda *args, operation=name, **kwargs: block(operation))

    fake_usage(ai_usage_probes, ai_usage_dlbd)


def fake_usage(ai_usage_probes, ai_usage_dlbd):
    async def reading():
        return {"fiveHour": {"usedPercent": 25, "resetsAt": None},
                "weekly": {"usedPercent": 50, "resetsAt": None}, "model": "Fixture"}

    ai_usage_probes.PROBES = dict.fromkeys(PROVIDERS, reading)
    ai_usage_dlbd.UsageStore = lambda: None


if __name__ == "__main__":
    directory = Path(sys.argv.pop(1))
    sys.argv.pop(0)
    script = Path(sys.argv[0])
    sys.path[0] = str(script.parent)
    install(script.parents[1], directory)
    runpy.run_path(str(script), run_name="__main__")
elif __name__ == "_fixture_usage":
    root = Path(__file__).resolve().parents[1]
    install(root, root)
