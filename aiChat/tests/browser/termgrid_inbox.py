"""Run both apps' static modules on separate test origins with no live writes."""

import argparse
import json
import re
import sys
from collections import Counter, deque
from pathlib import Path
from time import monotonic, time
from urllib.parse import urlsplit

from _support.assets import watch_assets
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect, sync_playwright
from side_panels import mock_chat_routes

CHAT = "http://127.0.0.1:18338"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from aichat.server.csp_reports import index_policy, termgrid_port

HOST = f"http://127.0.0.1:{termgrid_port()}"


def fixture_path(url):
    path = urlsplit(url).path
    if path == "/" or re.fullmatch(r"/static/[\w./-]+", path):
        return path[:100]
    return "<other>"


def browser_timing(request):
    # startTime is epoch ms. The response offsets are relative to that start,
    # not to the Python monotonic clock. -1 means the event isn't available.
    timing = request.timing
    return {key: timing.get(key, -1) for key in ("startTime", "responseStart", "responseEnd")}


class TimedRoute:
    """Only the HTTP operations used by this fixture and mock_chat_routes."""

    def __init__(self, route, mark):
        self.request = route.request
        self._route = route
        self._mark = mark

    def fulfill(self, **kwargs):
        self._mark("call")
        try:
            result = self._route.fulfill(**kwargs)
        except Exception as exc:
            self._mark("raised", type(exc).__name__)
            raise
        self._mark("return")
        return result


class InboxRoutes:
    """Track overlapping HTTP callbacks by request, including repeated URLs."""

    def __init__(self, page):
        self._page = page
        self.route_web_socket = page.route_web_socket
        self._start = monotonic()
        self._requests = {}
        self.errors = Counter()
        page.on("pageerror", self._page_error)
        self.goto_clock = None
        self._stages = deque(maxlen=8)
        page.on("request", lambda request: self._mark(request, "request"))
        page.on("requestfinished", lambda request: self._mark(request, "finished"))
        page.on("requestfailed", lambda request: self._mark(request, "failed", request.failure))
        self.loading_host = False
        self.chat_committed = False
        self.violations = deque(maxlen=8)
        page.on("framenavigated", self._navigated)
        page.on("console", self._console)
        page.add_init_script("""document.addEventListener('securitypolicyviolation', event => {
            const role = window === window.top ? 'host' : 'child';
            console.debug('inbox-csp ' + role + ' ' + event.effectiveDirective + ' ' + event.disposition);
        });""")
        page.on("domcontentloaded", lambda: self.stage("DOMContentLoaded"))

    def _page_error(self, error):
        allowed = {"Error", "TypeError", "ReferenceError", "SyntaxError", "RangeError", "URIError", "EvalError"}
        name = getattr(error, "name", None)
        self.errors[name if name in allowed else "other"] += 1

    def _navigated(self, frame):
        self.stage(fixture_path(frame.url))
        if frame.parent_frame and frame.url.partition("?")[0].partition("#")[0] == CHAT + "/static/index.html":
            self.chat_committed = True

    def _console(self, message):
        if message.type == "debug" and re.fullmatch(
            r"inbox-csp (host|child) [a-z-]{1,48} (enforce|report)", message.text
        ):
            self.violations.append((self._ms(), message.text))

    def _ms(self):
        return round((monotonic() - self._start) * 1000, 2)

    def stage(self, name):
        stamp = self._ms()
        if name == "goto":
            self.goto_clock = (stamp, round(time() * 1000, 3))
        self._stages.append((stamp, name))

    def _mark(self, request, event, detail=None):
        events = self._requests.setdefault(request, {})
        events[event] = self._ms()
        if detail and re.fullmatch(r"(?:net::ERR_[A-Z_]+|[A-Za-z]+Error)", detail):
            events["error"] = detail

    def route(self, pattern, handler, **options):
        def handle(route):
            request = route.request
            self._mark(request, "handler")
            try:
                return handler(TimedRoute(route, lambda *args: self._mark(request, *args)))
            finally:
                self._mark(request, "handler_exit")

        self._page.route(pattern, handle, **options)

    def _navigation_report(self):
        frames = [("child" if f.parent_frame else "host", fixture_path(f.url)) for f in self._page.frames]
        return (f"goto (monotonic ms, epoch ms)={self.goto_clock} "
                f"frames={len(frames)} {frames} chat_committed={self.chat_committed} "
                f"CSP={list(self.violations)}; browser startTime epoch ms, response offsets ms (-1 unavailable)")

    def report(self, navigation_timeout=False):
        # A finish event can precede the return from fulfill. Keep both signals.
        outstanding = 0
        rows = []
        for number, (request, events) in enumerate(self._requests.items(), 1):
            url = urlsplit(request.url)
            pending = "finished" not in events and "failed" not in events
            outstanding += pending
            workspace = url.path == "/static/web-workspaces.js"
            priority = (workspace, pending,
                        "call" in events and "return" not in events, "failed" in events,
                        events.get("return", 0) - events.get("call", 0))
            line = f"#{number} {url.port} {fixture_path(request.url)} {events}"
            if navigation_timeout and (workspace or pending):
                line += f" browser={browser_timing(request)}"
            rows.append((priority, line))
        rows.sort(key=lambda row: row[0], reverse=True)
        header = (f"Inbox navigation: {list(self._stages)} (monotonic ms, now={self._ms()}), "
                  f"outstanding={outstanding}, total={len(rows)}, page errors={dict(self.errors)}")
        if navigation_timeout:
            header += "\n" + self._navigation_report()
        # Workspace first, then every pending request, even when there are more than 12.
        limit = max(12, outstanding + 1) if navigation_timeout else 12
        return "\n".join([header, *(line for _, line in rows[:limit])])


def check(page, termgrid, screenshots):
    routes = InboxRoutes(page)
    try:
        check_inbox(page, routes, termgrid, screenshots)
    except Exception as exc:
        try:
            exc.add_note(routes.report(isinstance(exc, PlaywrightTimeoutError) and routes.loading_host))
        except (ValueError, PlaywrightError) as diagnostic_error:
            exc.add_note(f"Inbox route diagnostics unavailable: {type(diagnostic_error).__name__}")
        raise


def check_inline_blocked(frame):
    frame.evaluate("""() => {
        document.addEventListener("securitypolicyviolation", event => {
            if (event.blockedURI === "inline" && event.disposition === "enforce"
                    && event.effectiveDirective === "script-src-elem") window.inlineBlocked = true;
        });
        const script = document.createElement("script");
        script.textContent = "window.inlineRan = true";
        document.head.append(script);
    }""")
    frame.wait_for_function("() => window.inlineBlocked === true || window.inlineRan === true")
    assert frame.evaluate("() => window.inlineBlocked === true && !window.inlineRan")


def check_foreign_parent(page):
    foreign = "http://127.0.0.1:81/"
    page.route(foreign, lambda r: r.fulfill(
        content_type="text/html", body=f'<iframe src="{CHAT}/static/index.html"></iframe>',
    ))
    with page.expect_console_message(lambda msg: "frame-ancestors" in msg.text and msg.type == "error"):
        page.goto(foreign)
    assert all(frame.url != CHAT + "/static/index.html" for frame in page.frames)


def check_inbox(page, routes, termgrid, screenshots):
    posts = []

    def connected(socket):
        def receive(data):
            if json.loads(data).get("type") == "load_earlier":
                socket.send(json.dumps({"type": "history_earlier", "channel": "general", "has_more": False,
                                        "messages": [{"id": 9, "sender": "worker", "channel": "general", "type": "decision",
                                                          "text": "@Derek Approve the new sidebar layout? Keep teams and groups in reporting order.",
                                                          "time": "18:50", "metadata": {"choices": ["YES", "NO"]}}]}))
        socket.on_message(receive)

    mock_chat_routes(routes, connected)
    # Keep all requests on the configured desktop origin inside the fixture.
    page.route(HOST + "/**", lambda route: route.abort())
    page.add_init_script("window.__SESSION_TOKEN__ = 'browser-test-token'")
    routes.route(CHAT + "/static/**", lambda r: r.fulfill(path=ROOT / urlsplit(r.request.url).path[1:]))
    routes.route(CHAT + "/static/index.html", lambda r: r.fulfill(
        path=ROOT / "static/index.html", headers={"Content-Security-Policy": index_policy()},
    ))
    routes.route(HOST + "/static/**", lambda r: r.fulfill(path=termgrid / urlsplit(r.request.url).path[1:]))
    markup = (termgrid / "static/index.html").read_text(encoding="utf-8")
    body = markup.split("<body>")[1].split("</template>")[0]
    routes.route(HOST + "/", lambda r: r.fulfill(content_type="text/html", body=f"""
        <!doctype html><html data-theme="night"><meta charset="utf-8"><link rel="stylesheet" href="/static/style.css"><link rel="stylesheet" href="/static/team-setup.css"><body>{body}</template>
        <script type="module">
        import {{createWebWorkspaces}} from '/static/web-workspaces.js';
        const space = {{name:'aiChat', type:'web', id:1, url:'{CHAT}/static/index.html'}};
        window.select = createWebWorkspaces(document.querySelector('.grid'), () => {{}});
        window.chat = space;
        window.select(space,[space]);
        </script>"""))
    rows = [
        {"job": None, "id": 9, "channel": "general", "sender": "worker", "timestamp": 1797562200,
             "summary": "@Derek Approve the new sidebar layout? Keep teams and groups in reporting order.",
             "choices": ["YES", "NO"]},
        {"job": 42, "id": 0, "channel": "general", "sender": "worker", "timestamp": 1797562500,
             "summary": "@Derek Keep drafts separate for each Job?",
             "choices": ["Dismiss", "Accept"]},
    ]

    def api(route):
        if route.request.method == "POST":
            posts.append((urlsplit(route.request.url).path, route.request.post_data_json))
            rows.pop(0)
            route.fulfill(json={"ok": True})
        else:
            route.fulfill(json=rows if route.request.url.endswith("/inbox") else [])

    routes.route(CHAT + "/api/inbox", api)
    routes.route(CHAT + "/api/**/resolve*", api)
    watch_assets(page)
    routes.stage("goto")
    routes.loading_host = True
    page.goto(HOST)
    routes.loading_host = False
    routes.stage("loaded")
    expect(page.locator(".workspace-inbox")).to_have_count(0)
    button = page.frame_locator("iframe").get_by_role("button", name="Inbox, 2 unanswered")
    expect(button).to_be_visible()
    frame = page.frames[1]
    check_inline_blocked(frame)
    frame.evaluate("""() => {
      Hub.emit('jobs', {data:[{id:42,title:'Review',status:'open',channel:'general',messages:[]}]});
      handleServerEvent({type:'history',messages:[{id:10,channel:'general',sender:'worker',
        text:'The layout is ready for review.',type:'chat',time:'18:51'}]});
      handleServerEvent({type:'history_complete',has_more:{general:true}});
    }""")
    button.click()
    panel = frame.locator("#inbox-panel")
    expect(panel.locator(".decision-choice")).to_have_text(["NO", "YES", "Dismiss", "Accept"])
    panel.locator(".inbox-body").first.click()
    expect(frame.locator("#message-9")).to_have_class(re.compile("highlight"))
    expect(panel.locator("article")).to_have_count(2)
    if screenshots:
        screenshots.mkdir(exist_ok=True, parents=True)
        page.screenshot(path=screenshots / "inbox.png")
    panel.locator(".inbox-body").last.click()
    expect(frame.locator("#main-job-view")).to_have_js_property("hidden", False)
    expect(panel.locator("article")).to_have_count(2)
    expect(panel.locator(".inbox-body").last).to_be_focused()
    panel.locator(".inbox-body").first.click()
    expect(panel.locator(".inbox-body").first).to_be_focused()
    panel.get_by_text("YES", exact=True).click()
    expect(panel.locator("article")).to_have_count(1)
    panel.locator(".inbox-body").click()
    page.keyboard.press("Backspace")
    expect(panel.get_by_text("No pending choices.")).to_be_visible()
    assert posts == [("/api/messages/9/resolve_decision", {"choice": "YES"}),
                     ("/api/inbox", [[42, 0, 1797562500]])], posts
    rows.append({"job": 42, "id": 1, "channel": "general", "sender": "worker", "timestamp": 1797562550,
                     "summary": "Another suggestion", "choices": ["Dismiss", "Accept"]})
    frame.evaluate("Hub.emit('settings', {data:{}})")
    panel.get_by_text("Accept", exact=True).click()
    expect(panel.locator("article")).to_have_count(0)
    assert posts.pop() == ("/api/jobs/42/messages/1/resolve", {"resolution": "accepted"})
    page.set_viewport_size({"width": 960, "height": 720})
    if screenshots:
        page.screenshot(path=screenshots / "inbox-narrow.png")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
    # Escape hides only the selected entry. No decision request is sent.
    rows.extend([
        {"job": None, "id": 10, "channel": "general", "sender": "worker", "timestamp": 1797562600,
             "summary": "First decision", "choices": ["YES", "NO"]},
        {"job": None, "id": 11, "channel": "general", "sender": "worker", "timestamp": 1797562700,
             "summary": "Second decision", "choices": ["YES", "NO"]},
        {"job": None, "id": 12, "channel": "general", "sender": "worker", "timestamp": 1797562800,
             "summary": "Plain mention", "choices": []},
    ])
    frame.evaluate("Hub.emit('settings', {data:{}})")
    expect(panel.locator("article")).to_have_count(2)
    # The padded edge belongs to the card, even outside its text button.
    first = panel.locator("article").first
    first.click(position={"x": 8, "y": 8})
    expect(first).to_have_attribute("aria-current", "true")
    panel.locator(".decision-choices").last.click(position={"x": 3, "y": 5})
    expect(panel.locator("article").last).to_have_attribute("aria-current", "true")
    first.click(position={"x": 8, "y": 8})
    rows[0]["summary"] = "Updated while selected"
    frame.evaluate("Hub.emit('settings', {data:{}})")
    expect(first).to_contain_text("Updated while selected")
    expect(first.locator(".inbox-body")).to_be_focused()
    expect(panel).to_have_js_property("inert", False)
    page.keyboard.press("Escape")
    expect(frame.locator("#inbox-badge")).to_have_text("1")
    assert posts[2:] == [('/api/inbox', [[None, 10, 1797562600]])]
    page.set_viewport_size({"width": 1280, "height": 800})
    routes.stage("reload")
    page.reload()
    routes.stage("reloaded")
    toggle = page.frame_locator("iframe").locator("#inbox-toggle")
    expect(toggle).to_have_attribute("aria-label", "Inbox, 1 unanswered")
    toggle.click()
    frame = page.frames[1]
    panel = frame.locator("#inbox-panel")
    expect(panel.locator(".inbox-body")).to_contain_text("Second decision")
    panel.locator(".inbox-body").click()
    expect(panel).to_have_js_property("inert", False)
    expect(toggle).to_have_attribute("aria-label", "Inbox, 1 unanswered")
    toggle.click()
    panel.locator(".inbox-body").click()
    composer = frame.locator("#input")
    composer.fill("draft")
    composer.press("Backspace")
    expect(composer).to_have_value("draf")
    expect(panel.locator("article")).to_have_count(1)
    # A failed answer leaves the clicked card selected for dismissal.
    routes.route(CHAT + "/api/messages/11/resolve_decision", lambda r: r.fulfill(status=503, json={}), times=1)
    frame.evaluate("window.showActionError = () => {}")
    choice = panel.get_by_text("YES", exact=True)
    choice.click()
    expect(choice).to_be_enabled()
    expect(panel.locator("article")).to_have_attribute("aria-current", "true")
    page.keyboard.press("Backspace")
    expect(panel.get_by_text("No pending choices.")).to_be_visible()
    page.keyboard.press("Backspace")
    expect(panel).to_have_js_property("inert", False)
    assert posts[3:] == [('/api/inbox', [[None, 11, 1797562700]])]
    expect(panel).to_have_js_property("inert", False)
    # A choice submitted from the timeline clears the badge even without
    # receiving the corresponding WebSocket message_update.
    rows.insert(0, {"job": None, "id": 13, "channel": "general", "sender": "worker", "timestamp": 1797562900,
                        "summary": "Timeline choice", "choices": ["YES", "NO"]})
    toggle.click()
    frame.evaluate("Hub.emit('settings', {data:{}})")
    expect(panel.locator(".inbox-body")).to_contain_text("Timeline choice")
    frame.evaluate("resolveDecision(13, 'YES')")
    expect(panel.locator("article")).to_have_count(0)
    assert posts[-1] == ("/api/messages/13/resolve_decision", {"choice": "YES"})
    page.evaluate("window.select({type:'terminal'}, [window.chat])")
    expect(toggle).to_be_hidden()
    assert not routes.errors, routes.errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("termgrid", type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(reduced_motion="reduce")
        page.set_default_timeout(4000)
        check(page, args.termgrid, args.screenshots)
        check_foreign_parent(page)
        browser.close()
        print("PASS: TermGrid Inbox navigation, choices and workspace visibility")
