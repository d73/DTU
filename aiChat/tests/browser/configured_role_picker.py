"""Exercise both configured role pickers and the wrapper against a disposable server."""

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from traceback import extract_tb
from unittest.mock import patch
from urllib.parse import urlsplit

import agent_pill_order
from _support.registration_probe import RegistrationProbe
from agent_pill_order import free_ports, heartbeat, post, server
from playwright.sync_api import expect, sync_playwright
from role_mentions import fixture_install

sys.path.insert(0, str(agent_pill_order.ROOT))
from aichat.server.store import MessageStore
from aichat.wrappers.wrapper import _register_instance

TITLES = ["Architect", "Builder", "Designer", "Orchestrator", "QA", "Reviewer", "Support", "Warden"]


@contextmanager
def keep_online(url, probe):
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
                    probe.capture()
                    raise

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(refresh)
        primary = None
        try:
            yield agents.append
        except BaseException as exc:
            primary = exc
            probe.capture()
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


def check_picker(page, directory, setting, screenshot_dir):
    install = fixture_install(directory)
    local = install / "config.local.toml"
    if setting is None:
        local.unlink()
    else:
        local.write_text(setting, encoding="utf-8")
    data = directory / "data"
    data.mkdir()
    (data / "roles.json").write_text(json.dumps({"legacy": "Worker"}), encoding="utf-8")
    ports = free_ports()
    probe = RegistrationProbe()
    with (
        patch.object(agent_pill_order, "ROOT", install),
        server(directory, ports, probe=probe) as url,
        keep_online(url, probe) as track,
    ):
        legacy = post(url, "/api/register", {"base": "codex", "name": "legacy"})
        track(legacy)
        sent = post(url, "/api/send", {"text": "Role picker fixture"}, {"Authorization": f"Bearer {legacy['token']}"})
        page.route("https://cdn.jsdelivr.net/**", lambda route: route.fulfill(
            content_type="text/javascript", body="window.marked = {setOptions() {}, parse: text => text};",
        ))
        page.goto(url)
        page.wait_for_function("() => ws?.readyState === WebSocket.OPEN && historyReceived")
        pill = page.locator("#status-legacy")
        message = page.locator(f"#messages .message[data-sender=legacy][data-id='{sent['id']}']")
        bubble = message.locator(".bubble-role")
        status_picker = page.locator(".pill-popover")
        bubble_picker = page.locator(".bubble-role-picker")
        def open_picker(trigger):
            if trigger is bubble:
                message.hover()
            trigger.click()

        if setting is None:
            pill.click()
            expect(status_picker.get_by_role("button", name="None", exact=True)).to_be_visible()
            custom = status_picker.get_by_label("Custom role")
            custom.fill("Observer")
            custom.press("Enter")
            expect(bubble).to_have_text("Observer")
            open_picker(bubble)
            expect(bubble_picker.get_by_label("Custom role")).to_be_visible()
            expect(bubble_picker.get_by_role("button", name="Observer", exact=True)).to_be_visible()
            return

        track(_register_instance(urlsplit(url).port, "codex", name="pilot", role="Release Pilot"))
        for trigger, picker in ((pill, status_picker), (bubble, bubble_picker)):
            open_picker(trigger)
            custom = picker.get_by_label("Custom role")
            custom.fill("Flight Director")
            custom.press("Enter")
            expect(bubble).to_have_text("Flight Director")
            open_picker(trigger)
            picker.get_by_role("button", name="None", exact=True).click()
            expect(bubble).to_have_text("choose a role")
        if setting == "[role_groups]\n":
            return

        # Presets come from roles in this session, not from a static catalog.
        for index, title in enumerate(TITLES):
            track(_register_instance(urlsplit(url).port, "codex", name=f"preset{index}", role=title))
        expect(page.locator("#status-preset7")).to_be_attached()
        expect(pill).to_be_visible()
        expect(pill).to_have_class(re.compile(r"\bavailable\b"))
        pickers = ((pill, status_picker, "status"), (bubble, bubble_picker, "bubble"))
        for trigger, picker, prefix in pickers:
            open_picker(trigger)
            chips = picker.locator(".role-preset-chip")
            expect(chips).to_have_text(sorted([*TITLES, "Release Pilot"]))
            expect(chips.first).to_be_enabled()
            expect(picker.locator("input[placeholder^=Custom]")).to_have_count(1)
            expect(picker.locator('[aria-pressed="true"]')).to_have_count(0)
            if screenshot_dir:
                picker.screenshot(path=screenshot_dir / f"job181-{prefix}-unselected.png")
            chips.first.press("Escape")
            expect(picker).to_have_count(0)

        for trigger, picker, prefix in pickers:
            open_picker(trigger)
            reviewer = picker.get_by_role("button", name="Reviewer", exact=True)

            def reject(route):
                route.continue_(post_data=json.dumps({"role": "bad\nrole"}))
            page.route("**/api/roles/legacy", reject)
            reviewer.click()
            expect(picker.get_by_role("alert")).to_have_text("role must be a single line of 1 to 20 characters")
            page.unroute("**/api/roles/legacy", reject)
            reviewer.click()
            expect(picker).to_have_count(0)
            expect(bubble).to_have_text("Reviewer")
            expect(trigger).to_be_focused()
            open_picker(trigger)
            expect(reviewer).to_have_attribute("aria-pressed", "true")
            expect(reviewer).to_have_attribute("data-hint", "Click to clear role")
            if screenshot_dir:
                picker.screenshot(path=screenshot_dir / f"job181-{prefix}-selected.png")
            reviewer.press("Escape")
            expect(picker).to_have_count(0)
            expect(trigger).to_be_focused()
            open_picker(trigger)
            reviewer.click()
            expect(picker).to_have_count(0)
            expect(bubble).to_have_text("choose a role")
            open_picker(trigger)
            expect(reviewer).to_be_enabled()
            expect(picker.locator('[aria-pressed="true"]')).to_have_count(0)
            if screenshot_dir:
                picker.screenshot(path=screenshot_dir / f"job181-{prefix}-cleared.png")
            reviewer.press("Escape")

        headers = {"X-Session-Token": page.evaluate("window.__SESSION_TOKEN__")}
        for title in TITLES:
            result = page.request.post(f"{url}/api/roles/legacy", headers=headers, data={"role": title})
            assert result.ok and result.json()["role"] == title, title


def check_equivalent_leader_title(page, directory):
    install = fixture_install(directory)
    (install / "config.local.toml").write_text('[role_groups]\nleaders = ["Boss"]\n', encoding="utf-8")
    data = directory / "data"
    data.mkdir()
    # Presence rows share the sender with chat messages in restored history.
    presence = MessageStore(data / "messages.jsonl").add(
        "boss", "boss disconnected", msg_type="leave", channel="general",
    )
    probe = RegistrationProbe()
    with (
        patch.object(agent_pill_order, "ROOT", install),
        server(directory, free_ports(), probe=probe) as url,
        keep_online(url, probe) as track,
    ):
        leader = post(url, "/api/register", {"base": "codex", "name": "boss", "role": "Boß"})
        track(leader)
        sent = post(url, "/api/send", {"text": "Boss fixture"}, {"Authorization": f"Bearer {leader['token']}"})
        page.route("https://cdn.jsdelivr.net/**", lambda route: route.fulfill(
            content_type="text/javascript", body="window.marked = {setOptions() {}, parse: text => text};",
        ))
        page.goto(url)
        page.wait_for_function("() => ws?.readyState === WebSocket.OPEN && historyReceived")
        headers = {"X-Session-Token": page.evaluate("window.__SESSION_TOKEN__")}
        registry = data / "registry.json"
        expect(page.locator(f"#messages .join-msg[data-id='{presence['id']}'][data-sender=boss]")).to_have_count(1)
        message = page.locator(f"#messages .message[data-sender=boss][data-id='{sent['id']}']")
        bubble = message.locator(".bubble-role")
        for trigger, picker in (
            (page.locator("#status-boss"), page.locator(".pill-popover")),
            (bubble, page.locator(".bubble-role-picker")),
        ):
            restored = page.request.post(f"{url}/api/roles/boss", headers=headers, data={"role": "Boß"})
            assert restored.ok and restored.json()["role"] == "Boß"
            expect(bubble).to_have_text("Boß")
            instance = json.loads(registry.read_text(encoding="utf-8"))["instances"]["boss"]
            assert instance["identity_id"] == leader["identity_id"] and not instance.get("leader_authority")
            if trigger is bubble:
                message.hover()
            trigger.click()
            boss = picker.get_by_role("button", name="Boß", exact=True)
            expect(boss).to_have_attribute("aria-pressed", "true")
            boss.click()
            expect(picker).to_have_count(0)
            expect(bubble).to_have_text("choose a role")
            instance = json.loads(registry.read_text(encoding="utf-8"))["instances"]["boss"]
            assert instance["identity_id"] == leader["identity_id"] and not instance.get("leader_authority")
            assert not page.request.get(f"{url}/api/roles").json().get("boss")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--screenshot-dir", type=Path)
    args = parser.parse_args()
    configured = (
        '[role_groups]\nleaders = ["Warden", "Designer", "Architect", "Reviewer", "Orchestrator"]\n'
        'workers = ["Builder", "QA", "Support"]\n'
    )
    def report_failure(request):
        if request.resource_type in {"document", "script"}:
            print("Failed load", urlsplit(request.url).path, request.failure, flush=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"),
        )
        for setting in (configured, "[role_groups]\n", None):
            with TemporaryDirectory(prefix="role-picker-", dir=args.work_dir) as work_dir:
                page = browser.new_page(viewport={"width": 1200, "height": 800})
                page.on("requestfailed", report_failure)
                check_picker(page, Path(work_dir), setting, args.screenshot_dir)
                page.close()
        with TemporaryDirectory(prefix="role-equivalence-", dir=args.work_dir) as work_dir:
            page = browser.new_page(viewport={"width": 1200, "height": 800})
            page.on("requestfailed", report_failure)
            check_equivalent_leader_title(page, Path(work_dir))
        browser.close()
    print("PASS: configured pickers, Unicode-equivalent Leader clear, custom wrapper roles, empty and absent tables")


if __name__ == "__main__":
    main()
