"""TermGrid layout, shell startup and Inbox fixture timings."""

import asyncio
import json
import sys
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit

from benchmark_dtu import Pane, receive, start_pane

ROOT = Path(__file__).resolve().parents[1]


def layout_fixture(folder):
    template = {
        "executable": sys.executable,
        "args": ["-V"],
        "cwd": str(folder),
        "autoStart": False,
    }
    (folder / "templates.jsonc").write_text(
        json.dumps({"pane_templates": {"shell": template}})
    )
    panes = [
        {"id": f"pane{i}", "name": f"Shell {i}", "template": "shell"} for i in range(8)
    ]
    layout = folder / "layout.jsonc"
    layout.write_text(
        json.dumps(
            {
                "profile": "generic",
                "port": 8792,
                "template_file": "templates.jsonc",
                "workspaces": [{"workspace": "Benchmark", "panes": panes}],
            }
        )
    )
    return layout


async def spawn(folder):
    pane = Pane(
        {
            "id": "perf",
            "role": "shell",
            "title": "Benchmark",
            "cwd": str(folder),
            "command": [sys.executable, "-I", "-S", "-c", "print('READY', flush=True)"],
        },
        asyncio.get_running_loop(),
    )
    queue = asyncio.Queue()
    pane.connections.subscribe(queue)
    try:
        async with asyncio.timeout(10):
            start = perf_counter()
            await start_pane(pane)
            await receive(queue, b"READY")
            return (perf_counter() - start) * 1000
    finally:
        await asyncio.to_thread(pane.stop)
        if pane.reader:
            await asyncio.to_thread(pane.reader.join, 5)
            if pane.reader.is_alive():
                raise RuntimeError("PTY reader failed to exit")


def inbox(browser, record):
    from termgrid_inbox import InboxRoutes, check_inbox

    page = browser.new_page(reduced_motion="reduce")
    page.set_default_timeout(4000)
    try:
        routes = InboxRoutes(page)
        check_inbox(page, routes, ROOT / "TermGrid", None)
        paths = {"/static/web-workspaces.js": "workspaces", "/api/inbox": "inbox"}
        for request, events in routes._requests.items():
            name = paths.get(urlsplit(request.url).path)
            if not name or request.method != "GET":
                continue
            for stage in ("handler", "return", "finished"):
                record(name + "_" + stage, events[stage] - events["request"])
            del paths[urlsplit(request.url).path]
        if paths:
            raise RuntimeError(f"Missing routes: {paths}")
    finally:
        page.close()


def grid(folder, samples, record):
    from backend.layout_config import load_layout
    from playwright.sync_api import sync_playwright

    sys.path.insert(0, str(ROOT / "aiChat/tests/browser"))
    layout = layout_fixture(folder)
    with asyncio.Runner() as runner:
        for i in range(samples + 1):
            start = perf_counter()
            config = load_layout(layout)
            duration = (perf_counter() - start) * 1000
            if len(config.panes) != 8:
                raise RuntimeError("Incomplete layout")
            ready = runner.run(spawn(folder))
            if i:
                record("layout", duration)
                record("spawn", ready)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            inbox(browser, lambda *_: None)
            for _ in range(samples):
                inbox(browser, record)
        finally:
            browser.close()
