"""Verify alphabetical person pickers and saved pill order across profiles."""

import argparse
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from _support.assets import watch_assets
from _support.online import keep_online
from agent_pill_order import ROOT, free_ports, heartbeat, post, register, server
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(ROOT))
from aichat.jobs.jobs import JobStore
from aichat.server.schedules import ScheduleStore


def open_room(browser, url):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.route("https://cdn.jsdelivr.net/**", lambda route: route.fulfill(
        body="window.marked = {setOptions() {}, parse: text => text};",
    ))
    watch_assets(page)
    page.goto(url)
    page.wait_for_function("() => ws?.readyState === WebSocket.OPEN && _agentConfigReady")
    return page


def expect_order(page, selector, expected, key="agent"):
    try:
        page.wait_for_function("""([selector, key, expected]) => {
            const values = [...document.querySelectorAll(selector)].map(node =>
                key === 'value' ? (node.value ?? node.dataset.value) : node.dataset[key]);
            return JSON.stringify(values) === JSON.stringify(expected);
        }""", arg=[selector, key, expected])
    except PlaywrightTimeoutError as exc:
        exc.add_note(f"Order for {selector} ({key}): expected={expected}")
        try:
            exc.add_note(f"Room: {order_snapshot(page, selector, key)}")
        except PlaywrightError as error:
            exc.add_note(f"Order snapshot unavailable: {type(error).__name__}")
        raise


def order_snapshot(page, selector, key):
    return page.evaluate("""([selector, key]) => {
        const actual = [...document.querySelectorAll(selector)].map(node =>
            key === 'value' ? (node.value ?? node.dataset.value) : node.dataset[key]);
        const pills = [...document.querySelectorAll('#agent-status .status-pill')];
        const states = ['pending', 'available', 'working', 'offline', 'quota-paused'];
        return {
            actual, pillCount: pills.length,
            pills: pills.map(p => [p.dataset.agent, states.find(s => p.classList.contains(s)) ?? 'unknown']),
            roster: Object.entries(agentConfig).map(([name, cfg]) => [name, cfg.state]),
            ready: _agentConfigReady, socket: ws?.readyState, historyLoading,
            pendingOrder: pendingAppearanceSettings.has('agent_pill_order')
        };
    }""", [selector, key])


def save_order(page, identities):
    page.evaluate("order => saveAppearanceSettings({agent_pill_order: order})", identities)
    page.wait_for_function("() => !pendingAppearanceSettings.has('agent_pill_order')")


def cross_lease_boundary(page, url):
    """Hold setup until the server removes a later, unrenewed registration."""
    sentinel = register(url, "lease-sentinel", "Lease sentinel")
    heartbeat(url, sentinel)
    page.wait_for_function("() => Object.hasOwn(agentConfig, 'lease-sentinel')")
    page.wait_for_function("() => !Object.hasOwn(agentConfig, 'lease-sentinel')")


def check_lists(browser, directory, screenshot, fallback_screenshot, *, check_expiry=False):
    data = directory / "data"
    data.mkdir()
    jobs = JobStore(data / "jobs.json")
    job = jobs.create("Review agent lists", "task", "general", "user", status="done")
    jobs.add_message(job["id"], "user", "Keep an open menu during reorder.")
    ScheduleStore(data / "schedules.json").create("Order targets", ["num-ten", "all", "num-two"])
    roster = [("num-ten", "c10"), ("upper", "Coder"), ("num-two", "c2"), ("lower", "coder")]
    ports = free_ports()
    # The registry expires a one-shot heartbeat after 15 s, even while a room is loading.
    with server(directory, ports) as url, keep_online(url) as track:
        agents = {}
        for name, label in roster:
            agent = agents[name] = register(url, name, label)
            track(agent)
            heartbeat(url, agent)
        first, second = open_room(browser, url), open_room(browser, url)
        errors = []
        for page in (first, second):
            page.on("pageerror", lambda error: errors.append(str(error)))
        if check_expiry:
            cross_lease_boundary(first, url)
        first.locator("#settings-toggle").click()
        first.get_by_text("Alerts & Sounds", exact=True).click()
        fallback = ["num-two", "num-ten", "lower", "upper"]
        expect_order(first, "#agent-status .status-pill", fallback)
        expect_order(first, "#sound-settings select", ["default", *fallback])
        if fallback_screenshot:
            first.screenshot(path=fallback_screenshot, animations="disabled")
        sound = first.locator('#sound-settings select[data-agent="num-two"]')
        sound.focus()
        input_box = second.locator("#input")
        input_box.fill("@")
        expect_order(second, "#mention-menu .mention-item", ["all", *fallback], "name")
        input_box.press("ArrowDown")
        expect(second.locator("#mention-menu .active")).to_have_attribute("data-name", "num-two")

        # An absent identity is ignored and newly unsorted agents follow the fallback.
        save_order(first, ["a" * 32, agents["upper"]["identity_id"], agents["num-ten"]["identity_id"]])
        partial = ["upper", "num-ten", "num-two", "lower"]
        expect_order(first, "#sound-settings select", ["default", *partial])
        expect(sound).to_be_focused()
        expect_order(second, "#mention-menu .mention-item", ["all", *fallback], "name")
        expect(second.locator("#mention-menu .active")).to_have_attribute("data-name", "num-two")
        expect(input_box).to_be_focused()
        input_box.press("Tab")
        expect(input_box).to_have_value("@num-two ")

        first.locator("#status-num-two").press("Alt+Shift+ArrowLeft")
        expect_order(second, "#agent-status .status-pill", ["upper", "num-two", "num-ten", "lower"])
        first.wait_for_function("() => !pendingAppearanceSettings.has('agent_pill_order')")
        second.locator("#jobs-toggle").click()
        second.get_by_role("button", name=f'Job #{job["id"]}: Review agent lists', exact=True).click()
        expect(second.locator("#jobs-conversation-view")).to_be_visible()
        second.mouse.move(0, 0)
        input_box.fill("")
        input_box.fill("@")
        input_box.press("ArrowDown")
        expect_order(second, "#mention-menu .mention-item", ["all", *fallback], "name")
        second.locator('#mention-menu [data-name="num-two"]').click()
        second.mouse.move(0, 0)
        input_box.fill("")
        input_box.fill("@")
        second.locator('#mention-menu [data-name="num-two"]').hover()
        second.mouse.move(0, 0)
        input_box.press("ArrowDown")
        expect(second.locator("#mention-menu .active")).to_have_attribute("data-name", "num-ten")
        input_box.press("ArrowUp")
        expect(second.locator("#mention-menu .active")).to_have_attribute("data-name", "num-two")
        second.evaluate("""() => {
            const menu = document.getElementById('mention-menu');
            window.activeAgentOption = menu.querySelector('.active');
            window.selectionChanges = 0;
            new MutationObserver(records => window.selectionChanges += records.length)
                .observe(menu, {subtree: true, attributes: true, attributeFilter: ['aria-activedescendant', 'aria-selected']});
        }""")

        custom = ["lower", "num-ten", "upper", "num-two"]
        save_order(first, [agents[name]["identity_id"] for name in custom])
        expect_order(second, "#agent-status .status-pill", custom)
        expect(second.locator("#mention-all-toggle")).to_have_attribute(
            "data-hint", "All: " + ", ".join("@" + name for name in custom))
        expect_order(second, "#mention-menu .mention-item", ["all", *fallback], "name")
        chosen = second.locator('#mention-menu [data-name="num-two"]')
        expect(chosen).to_have_attribute("aria-selected", "true")
        expect(chosen).to_have_class("mention-item active")
        expect(input_box).to_be_focused()
        assert chosen.evaluate("option => option === window.activeAgentOption && window.selectionChanges === 0")
        if screenshot:
            second.locator("#jobs-panel").screenshot(path=screenshot)
        input_box.press("Escape")
        job_input = second.locator("#input")
        job_input.fill("@")
        expect_order(second, "#mention-menu .mention-item", ["all", *fallback], "name")
        job_input.fill("@num")
        typed_matches = ["num-two", "num-ten"]
        expect_order(second, "#mention-menu .mention-item", typed_matches, "name")
        if second.locator("#mention-menu .active").get_attribute("data-name") == "num-ten":
            job_input.press("ArrowUp")
        expect(second.locator("#mention-menu .active")).to_have_attribute("data-name", "num-two")
        job_input.press("ArrowDown")
        active = second.locator("#mention-menu .active")
        expect(active).to_have_attribute("data-name", "num-ten")
        active_id = active.get_attribute("id")
        reversed_order = list(reversed(custom))
        save_order(first, [agents[name]["identity_id"] for name in reversed_order])
        expect_order(second, "#agent-status .status-pill", reversed_order)
        expect(second.locator("#mention-all-toggle")).to_have_attribute(
            "data-hint", "All: " + ", ".join("@" + name for name in reversed_order))
        expect_order(second, "#mention-menu .mention-item", typed_matches, "name")
        expect(active).to_have_attribute("data-name", "num-ten")
        expect(job_input).to_have_attribute("aria-activedescendant", active_id)
        expect(job_input).to_be_focused()
        job_input.press("Enter")
        expect(job_input).to_have_value("@num-ten ")
        job_input.fill("")
        save_order(first, [agents[name]["identity_id"] for name in custom])
        expect_order(second, "#agent-status .status-pill", custom)

        second.locator("#job-waiting-toggle").click()
        alphabetical = ["person:num-two", "person:num-ten", "person:lower", "person:upper", "person:user"]
        choices = '#job-waiting-picker [role="group"][aria-label="Agents"] [role="option"]'
        expect_order(second, choices, alphabetical, "value")
        save_order(first, [agents[name]["identity_id"] for name in reversed(custom)])
        expect_order(second, "#agent-status .status-pill", list(reversed(custom)))
        expect_order(second, choices, alphabetical, "value")
        second.locator("#job-waiting-toggle").click()
        second.locator("#job-waiting-toggle").click()
        expect_order(second, choices, alphabetical, "value")

        first.get_by_role("button", name="Start a session").click()
        designer = first.locator("#session-design-agent")
        expect_order(first, "#session-design-agent option", list(reversed(custom)), "value")
        designer.select_option("upper")
        save_order(second, [agents[name]["identity_id"] for name in custom])
        expect_order(first, "#session-design-agent option", custom, "value")
        expect(designer).to_have_value("upper")
        first.evaluate("showCastPreview('debate')")
        cast_options = first.locator(".session-cast-select").first.locator("option")
        expect(cast_options).to_have_count(len(custom) + 1)
        assert cast_options.evaluate_all("options => options.map(option => option.value)") == [*custom, "user"]

        # Keep only event kinds and rename evidence, never raw frames or credentials.
        second.evaluate("""() => {
            const events = window.renameEvents = [];
            ws.addEventListener('close', event => events.push(['close', event.code]));
            ws.addEventListener('message', ({data}) => {
                try {
                    const event = JSON.parse(data);
                    if (event.type === 'agents') events.push(['agents', Object.keys(event.data || {})]);
                    if (event.type === 'agent_renamed') events.push([event.type, event.old_name, event.new_name]);
                    if (event.type === 'settings') events.push(['settings', event.data?.agent_pill_order?.length]);
                } catch {
                    // Diagnostic observers must not turn malformed frames into page errors.
                    events.push(['unparsed']);
                }
                if (events.length > 12) events.shift();
            });
        }""")
        token = second.evaluate("window.SESSION_TOKEN")
        renamed = post(url, "/api/label/lower", {"label": "Zulu"}, {"X-Session-Token": token})
        assert renamed["new_name"] == "zulu"
        heartbeat(url, agents["lower"], "zulu")
        expected = ["zulu", *custom[1:]]
        try:
            expect_order(second, "#agent-status .status-pill", expected)
        except PlaywrightTimeoutError as exc:
            snapshot = """() => ({
                pills: [...document.querySelectorAll('#agent-status .status-pill')].map(el => el.dataset.agent),
                configured: Object.keys(agentConfig),
                ordered: presenceUi.orderedAgentEntries().map(([name]) => name),
                pending: pendingAppearanceSettings.has('agent_pill_order'),
                socket: ws?.readyState, historyLoading, events: window.renameEvents?.slice(-12)
            })"""
            exc.add_note(f"Rename lower to zulu: expected={expected}, page errors={errors}")
            for name, page in (("second", second), ("first", first)):
                try:
                    exc.add_note(f"{name}: {page.evaluate(snapshot)}")
                except PlaywrightError as error:
                    exc.add_note(f"{name} snapshot unavailable: {type(error).__name__}")
            raise
        second.reload()
        expect_order(second, "#agent-status .status-pill", expected)
        expect_order(second, "#sound-settings select", ["default", *expected])
        second.locator("#schedules-toggle").click()
        expect(second.locator(".schedule-targets")).to_have_text("@num-ten @all @num-two")
        save_order(second, [agents[name]["identity_id"] for name in ("num-two", "num-ten")])
        expect(second.locator(".schedule-targets")).to_have_text("@num-two @all @num-ten")

        second.evaluate("""applyAgentConfig({...agentConfig,
            pending: {identity_id: 'f'.repeat(32), state: 'pending', label: 'Pending'},
        })""")
        expect(second.locator("#status-pending")).to_have_count(1)
        expect(second.locator('#sound-settings select[data-agent="pending"]')).to_have_count(1)
        second.locator("#input").fill("@")
        expect(second.locator('#mention-menu [data-name="pending"]')).to_have_count(0)
        expect(second.locator('#mention-menu [data-name="all"]')).to_be_visible()

        people = ["a1", "a2", "a3", "a4", "a5", "a6", "a7", "a8",
                  "fischer", "karpov", "kasparov", "magnus", "vishy"]
        second.evaluate("""names => applyAgentConfig(Object.fromEntries(names.map((name, index) =>
            [name, { label: name[0].toUpperCase() + name.slice(1),
                identity_id: index.toString(16).padStart(32, '0'), state: 'active' }])))""", list(reversed(people)))
        main_input = second.locator("#input")
        main_input.fill("")
        main_input.fill("@")
        expect_order(second, "#mention-menu .mention-item", ["all", *people], "name")
        main_input.press("ArrowDown")
        main_input.press("Enter")
        expect(main_input).to_have_value("@a1 ")
        assert not errors, errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--fallback-screenshot", type=Path)
    parser.add_argument("--check-expiry", action="store_true", help="Exercise a full registration lease before Settings")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="agent-list-order-", dir=args.work_dir) as scratch, sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=os.environ.get("AICHAT_TEST_BROWSER"))
        check_lists(browser, Path(scratch), args.screenshot, args.fallback_screenshot, check_expiry=args.check_expiry)
        browser.close()
    print("PASS: filtered agent ordering, focused menus, fallback, identity rename, reload, and cross-profile sync")


if __name__ == "__main__":
    main()
