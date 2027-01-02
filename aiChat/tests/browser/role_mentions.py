"""Exercise role selection and message routing in an isolated browser session."""

import argparse
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns
from tempfile import TemporaryDirectory
from unittest.mock import patch

import agent_pill_order
from _support import role_probe
from _support.online import keep_online
from agent_pill_order import free_ports, post, server
from aichat.jobs.wake_queue import read_spooled_trigger
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect, sync_playwright


def fixture_install(directory):
    install = directory / "install"
    root = agent_pill_order.ROOT
    for name in ("aichat", "static", "patterns", "session_templates"):
        copytree(root / name, install / name, ignore=ignore_patterns("__pycache__"))
    copytree(root / "scripts", install / "scripts")
    copy2(root / "config" / "config.toml", install)
    (install / "config.local.toml").write_text(
        '[role_groups]\n'
        'leaders = ["Architect", "Reviewer", "Orchestrator", "Security Lead", "UX Lead"]\n'
        'workers = ["Builder", "QA"]\n',
        encoding="utf-8",
    )
    copy2(role_probe.__file__, install / "scripts/run.py")
    return install


@contextmanager
def profile(directory):
    import msvcrt
    root = directory / "termgrid"
    runtime = root / "logs/runtime"
    runtime.mkdir(parents=True)
    (root / "config").mkdir()
    members = {name: {"reportsTo": "Council"} for name in ("fischer", "rev-a", "orch-a", "sec-a", "ux-a")}
    members["builder-a"] = {"reportsTo": "Assembly"}
    team = {"groups": {"Council": {}, "Assembly": {"reportsTo": "Council"}}, "members": members}
    (root / "config/teams.jsonc").write_text(json.dumps({
        "teams": {"Example": team}, "agents": {name: {} for name in members},
    }), encoding="utf8")
    owner = json.dumps({"team": "Example"}).encode()
    (runtime / ".termgrid-active-team.json").write_bytes(owner)
    with (runtime / ".termgrid-team.lock").open("w+b") as lock:
        lock.write(b"0" + owner)
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def check_browser(page, directory, screenshot, picker_only=False):
    install = fixture_install(directory)
    saved_roles = {
        "watch-a": "Observer",
        "custom-lead": "-Council-", "custom-work": "-Assembly-",
        "legacy-lead": "Leader", "wide-lead": "Ｌｅａｄｅｒ",
        "legacy-work": "Worker", "wide-work": "Ｗｏｒｋｅｒ",
    }
    data = directory / "data"
    data.mkdir()
    (data / "roles.json").write_text(json.dumps(saved_roles), encoding="utf-8")
    probe = role_probe.RoleProbe(page)
    with (
        profile(directory),
        patch.object(agent_pill_order, "ROOT", install),
        server(directory, free_ports(), probe=probe) as url,
        keep_online(url) as track,
    ):
        agents = {}
        for name, role in (
            ("fischer", "Architect"), ("rev-a", "Reviewer"), ("orch-a", "Orchestrator"),
            ("sec-a", "Security Lead"), ("ux-a", "UX Lead"), ("builder-a", "Builder"),
            ("watch-a", None), ("custom-lead", None), ("custom-work", None),
        ):
            registration = {"base": "codex", "name": name}
            if role is not None:
                registration["role"] = role
            agents[name] = post(url, "/api/register", registration)
            track(agents[name])
        page.route("https://cdn.jsdelivr.net/**", lambda route: route.fulfill(
            content_type="text/javascript",
            body="window.marked = {setOptions() {}, parse: text => text};",
        ))
        page.goto(url)
        page.wait_for_function("() => ws?.readyState === WebSocket.OPEN && historyReceived")

        headers = {"X-Session-Token": page.evaluate("window.__SESSION_TOKEN__")}

        def read_status():
            response = page.request.get(f"{url}/api/status", headers=headers)
            assert response.ok, response.status
            return response.json()

        status = read_status()
        assert status["rev-a"]["role"] == "Reviewer"
        assert status["rev-a"]["mention_role"] == ["reviewer", "Reviewer"]
        assert status["rev-a"]["mention_roles"] == [["reviewer", "Reviewer"]]
        assert status["rev-a"]["profile_group"] == ["council", "Council"]
        assert status["watch-a"]["profile_group"] is None

        row = page.locator("#mention-toggles")
        all_agents = row.locator("#mention-all-toggle")
        leaders = row.locator('[data-role="council"]')
        workers = row.locator('[data-role="assembly"]')
        grid = page.locator("#recipient-picker")
        draft = page.locator("#input")
        trigger = page.locator("#recipient-trigger")
        expect(row.locator(".mention-toggle:visible")).to_have_count(9)
        expect(all_agents).to_be_hidden()
        draft.fill("@rev-a Review this")
        trigger.click()
        expect(row.locator(":scope > button:visible")).to_have_text(["All", "Assembly", "Council"])
        trigger.click()
        expect(draft).to_have_value("@rev-a Review this")
        expect(row.locator('[data-agent="rev-a"]')).to_have_attribute("aria-pressed", "true")
        trigger.click()
        expect(all_agents).to_have_attribute("aria-pressed", "mixed")
        expect(leaders).to_have_attribute("aria-pressed", "mixed" if status["rev-a"]["profile_group"][0] == "council" else "false")
        for group in (all_agents, leaders):
            expect(group).not_to_contain_class("active")
        expect(workers).to_have_attribute("aria-pressed", "false")
        ordered_names = [name for name in reversed(agents) if name not in {"custom-lead", "custom-work"}]
        page.evaluate("order => saveAppearanceSettings({agent_pill_order: order})",
                      [agents[name]["identity_id"] for name in ordered_names])
        page.wait_for_function("() => !pendingAppearanceSettings.has('agent_pill_order')")
        draft.fill("Review this")
        for group in (all_agents, leaders, workers):
            expect(group).to_have_attribute("aria-pressed", "false")
        all_agents.click()
        expect(grid.locator(".mention-toggle")).to_have_count(9)
        expect(grid.locator(".mention-all-toggle")).to_have_text(["All", "Assembly", "Council"])
        expect(grid.locator(".mention-toggle").first).to_have_attribute("data-agent", "builder-a")
        page.keyboard.press("Escape")
        all_agents.click()
        everyone = grid.get_by_role("button", name="All", exact=True)
        everyone.click()
        expect(grid.locator(".mention-toggle.active")).to_have_count(9)
        everyone.click()
        expect(draft).to_have_value("Review this")
        assembly = grid.get_by_role("button", name="Assembly", exact=True)
        assembly.click()
        expect(draft).to_have_value("@builder-a Review this")
        expect(assembly).to_have_attribute("aria-pressed", "true")
        assembly.click()
        expect(draft).to_have_value("Review this")
        grid.locator('[data-agent="watch-a"]').click()
        grid.locator('[data-agent="rev-a"]').click()
        expect(draft).to_have_value("@rev-a @watch-a Review this")
        expect(leaders).to_have_attribute("aria-pressed", "mixed")
        page.keyboard.press("Escape")
        leaders.dblclick()
        expect(draft).to_have_value("@rev-a @watch-a Review this")
        leaders.click(delay=600)
        expect(grid).to_be_hidden()
        expect(leaders).to_have_attribute("aria-pressed", "true")
        expect(all_agents).to_have_attribute("aria-pressed", "mixed")
        assert draft.input_value().count("@rev-a") == 1
        leaders.click(delay=600)
        expect(draft).to_have_value("@watch-a Review this")
        leaders.press("Space")
        expect(grid.locator(".mention-toggle")).to_have_count(5)
        grid.locator('[data-agent="rev-a"]').click()
        selected = grid.locator('[data-agent="rev-a"]')
        assert selected.evaluate("el => getComputedStyle(el, '::before').content") == "none"
        if screenshot:
            page.screenshot(path=str(screenshot))
        selected.click(delay=600)
        expect(draft).to_have_value("@rev-a Review this")
        expect(draft).to_be_focused()
        expect(grid).to_be_hidden()
        draft.fill("Review this")
        page.emulate_media(reduced_motion="no-preference")
        for action in ("Enter", "Send"):
            if action == "Enter":
                draft.press("Enter")
            else:
                page.locator("#send").click(force=True)
            expect(draft).to_have_value("Review this")
            assert trigger.evaluate("""el => {
                const animations = el.getAnimations();
                const reminder = animations.find(a => a.effect.getTiming().iterations === 2);
                reminder?.finish();
                return !!reminder;
            }""")
        expect(all_agents).to_have_attribute("aria-pressed", "false")
        all_agents.click(delay=600)
        expect(all_agents).to_have_attribute("aria-pressed", "true")
        all_agents.click(delay=600)
        expect(draft).to_have_value("Review this")

        page.set_viewport_size({"width": 320, "height": 560})
        all_agents.click()
        expect(grid).to_be_visible()
        assert page.evaluate("""() => {
            const [at, field, mic, send] = ['recipient-trigger','input','mic','send']
                .map(id => document.getElementById(id).getBoundingClientRect());
            const center = rect => rect.top + rect.height / 2;
            const box = document.querySelector('.message-field').getBoundingClientRect();
            return at.bottom <= box.top && at.height >= 36 && field.width > 0 && [mic, send].every(r => Math.abs(center(r) - center(field)) < 2);
        }""")
        grid.locator(".mention-toggle").first.evaluate("el => el.textContent = 'LongAgentName'.repeat(6)")
        assert grid.evaluate("el => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().right <= innerWidth")
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 1200, "height": 800})

        if picker_only:
            return

        def wake_counts(text):
            counts = {}
            for name, agent in agents.items():
                queue = data / "identity_triggers" / agent["identity_id"]
                counts[name] = sum(
                    text in json.loads(read_spooled_trigger(path))["text"]
                    for path in queue.glob("*.json")
                )
            return counts

        def send_and_check(text, targets, retained=""):
            probe.mark("send")
            input_box = page.locator("#input")
            input_box.fill(text)
            # The initial socket can reconnect during the picker interactions.
            send_deadline = time.monotonic() + 5
            try:
                page.wait_for_function("""() => ws?.readyState === WebSocket.OPEN && historyReceived
                    && document.querySelector('#send').getAttribute('aria-disabled') === 'false'
                    && document.querySelector('#mention-menu').classList.contains('hidden')
                """, timeout=5000)
                input_box.press("Enter")
                remaining = (send_deadline - time.monotonic()) * 1000
                assert remaining > 0, "Send exceeded the draft assertion budget"
                expect(input_box).to_have_value(retained, timeout=remaining)
            except (PlaywrightTimeoutError, AssertionError) as error:
                state = page.evaluate("""() => ({
                    socket: ws?.readyState, historyReceived, focus: document.activeElement.id,
                    disabled: document.querySelector('#send').getAttribute('aria-disabled'),
                    menuHidden: document.querySelector('#mention-menu').classList.contains('hidden'),
                    status: document.querySelector('#attachment-status').textContent,
                })""")
                raise AssertionError((text, state)) from error
            deadline = time.monotonic() + 4
            # A responsive status endpoint no longer implies the wake worker finished.
            status_timing = None
            try:
                echo = page.wait_for_function(
                    "text => [...document.querySelectorAll('#messages .message')]"
                    ".find(row => row.dataset.rawText === text)?.dataset.id",
                    arg=text, timeout=4000,
                )
                echoed = time.monotonic()
                probe.mark("echo")
                remaining = (deadline - time.monotonic()) * 1000
                assert remaining > 0, (text, wake_counts(text))
                status_timing = (echoed, time.monotonic())
                response = page.request.get(f"{url}/api/status", headers=headers, timeout=remaining)
                status_timing = None
                probe.mark("GET returned")
                assert response.ok, response.status
                assert probe.wait_for_dispatch(echo.json_value(), deadline), wake_counts(text)
            except PlaywrightError as error:
                probe.status_failure(error, url, headers, status_timing)
                error.add_note(f"wakes={wake_counts(text)}")
                raise
            counts = wake_counts(text)
            assert {name: n for name, n in counts.items() if n} == dict.fromkeys(targets, 1), (text, targets, counts)

        leaders_before = {"fischer", "rev-a", "orch-a", "sec-a", "ux-a"}
        send_and_check("@Architect exact title without a pill", {"fischer"})
        send_and_check("@reviewer reviewer only", {"rev-a"})
        send_and_check("@Reviewer @CoUnCiL overlapping test", leaders_before)
        send_and_check("@assembly saved alias collision", {"builder-a"})
        send_and_check("@Orchestrator @SECURITY-LEAD @ux lead multi-word roles", {"orch-a", "sec-a", "ux-a"})
        send_and_check("@observer ungrouped role", {"watch-a"})

        def set_role(name, role):
            probe.mark("role POST")
            response = page.request.post(f"{url}/api/roles/{name}", data={"role": role},
                                         headers=headers)
            assert response.ok
            probe.mark("role POST returned")

        draft.fill("@QA check eligibility")
        expect(page.locator("#send")).to_be_disabled()
        leaders.focus()
        set_role("rev-a", "QA")
        expect(page.locator("#send")).to_be_enabled()
        expect(row.locator(".mention-role-toggle")).to_have_count(2)
        expect(leaders).to_be_focused()
        expect(workers).to_have_attribute("data-hint", "Assembly: @builder-a")
        send_and_check("@council after title change", leaders_before)
        send_and_check("@QA @assembly after title change", {"builder-a", "rev-a"})
        draft.fill("@QA check removal")
        expect(page.locator("#send")).to_be_enabled()
        set_role("rev-a", "")
        expect(page.locator("#send")).to_be_disabled()
        send_and_check("@council after clearing title", leaders_before)
        set_role("rev-a", "fischer")
        page.wait_for_function("() => _agentRoles['rev-a'] === 'fischer'")
        send_and_check("@fischer exact agent wins", {"fischer"}, "@fischer ")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--picker-only", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="role-mentions-", dir=args.work_dir) as work_dir, sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"),
        )
        check_browser(browser.new_page(viewport={"width": 1200, "height": 800}), Path(work_dir), args.screenshot, args.picker_only)
        browser.close()
    print("PASS: grouped recipient picker" if args.picker_only else
          "PASS: profile group pills and routing survive title changes")


if __name__ == "__main__":
    main()
