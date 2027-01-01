"""Index policies and local violation intake."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from aichat.server.csp_reports import index_policy
from aichat.server.security import SecurityMiddleware
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

ORIGIN = "http://127.0.0.1:8338"
PATH = "/csp-report"
HEADERS = {"origin": ORIGIN, "content-type": "application/csp-report", "sec-fetch-site": "same-origin"}
REPORT = {"csp-report": {
    "document-uri": ORIGIN + "/?token=private",
    "effective-directive": "script-src-attr",
    "blocked-uri": "inline",
    "source-file": ORIGIN + "/static/chat/socket.js?token=private#private",
    "line-number": 42,
    "script-sample": "private message",
}}


class ReportTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.add_middleware(
            SecurityMiddleware, port=8338, session_token="fixture", resolve_agent=lambda _: None,
            ready_path="/api/ready", plugin_asset_prefix="/plugins/",
        )

        @app.get("/")
        @app.get("/static/index.html")
        @app.get("/static/other.html")
        async def index():
            return HTMLResponse("<script>window.loaded = true</script>", headers={"Cache-Control": "no-store"})

        with patch("aichat.server.csp_reports.termgrid_port", return_value=19123):
            self.client = self.enterContext(TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 1234)))

    def test_index_policies(self):
        header = "Content-Security-Policy-Report-Only"
        for path in ("/", "/static/index.html"):
            response = self.client.get(path)
            self.assertEqual(response.headers["Content-Security-Policy"], (
                "script-src 'self'; object-src 'none'; base-uri 'self'; "
                "frame-ancestors 'self' http://127.0.0.1:19123 http://localhost:19123"
            ))
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(set(response.headers[header].split("; ")), {
                "default-src 'self'", "style-src 'self'", "img-src 'self' data:", "report-uri /csp-report",
            })
        other = self.client.get("/static/other.html")
        self.assertNotIn(header, other.headers)
        self.assertNotIn("Content-Security-Policy", other.headers)

    def test_termgrid_config_is_optional_and_only_allows_the_primary_port(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "TermGrid/config/default.template.jsonc"
            config.parent.mkdir(parents=True)
            with patch("aichat.server.csp_reports.INSTALL_ROOT", root / "aiChat"):
                base = "script-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
                self.assertEqual(index_policy(), base)
                for value in ("true", "1234.0", "0", "65536", '"1234; *"', "invalid"):
                    config.write_text('{"min_port": ' + value + '}', encoding="utf8")
                    self.assertEqual(index_policy(), base)
                config.write_text('{/* desktop */ "min_port": 9123, "max_port": 9130,}', encoding="utf8")
                self.assertEqual(index_policy(), base + " http://127.0.0.1:9123 http://localhost:9123")

    def test_invalid_reports(self):
        for body in (b"{", b"[]", b'{"csp-report":{}}', b'{"csp-report":1}', b"[" * 2000):
            self.assertEqual(self.client.post(PATH, headers=HEADERS, content=body).status_code, 400)
        for body in (b"x" * 16385, iter([b"x" * 8192, b"y" * 8193])):
            self.assertEqual(self.client.post(PATH, headers=HEADERS, content=body).status_code, 413)

    def test_local_same_origin_only(self):
        for changes in ({"origin": ""}, {"origin": "http://localhost:8338"}, {"sec-fetch-site": "cross-site"}):
            self.assertEqual(self.client.post(PATH, headers=HEADERS | changes, json=REPORT).status_code, 403)
        self.assertEqual(self.client.post(PATH, headers=HEADERS | {"content-type": "text/plain"},
                                          json=REPORT).status_code, 415)
        self.assertEqual(self.client.post("/api/messages", headers=HEADERS, json=REPORT).status_code, 403)

    def test_private_and_deduplicated(self):
        with self.assertLogs("aichat.server.csp_reports", level="WARNING") as logs:
            for _ in range(2):
                self.assertEqual(self.client.post(PATH, headers=HEADERS, json=REPORT).status_code, 204)
            other = REPORT["csp-report"] | {"blocked-uri": "https://private.invalid/private",
                                            "source-file": ORIGIN + "/private"}
            self.assertEqual(self.client.post(PATH, headers=HEADERS, json={"csp-report": other}).status_code, 204)
        self.assertEqual(len(logs.output), 2)
        self.assertIn("script-src-attr inline /static/chat/socket.js:42", logs.output[0])
        self.assertNotIn("private", str(logs.output))

    def test_rate_window_resets_without_logging_duplicates_again(self):
        with (patch("aichat.server.csp_reports.MAX_REPORTS", 2),
              patch("aichat.server.csp_reports.time") as clock,
              self.assertLogs("aichat.server.csp_reports", level="WARNING") as logs):
            clock.monotonic.return_value = time.monotonic()
            for expected in (204, 204, 429):
                self.assertEqual(self.client.post(PATH, headers=HEADERS, json=REPORT).status_code, expected)
            clock.monotonic.return_value += 60
            self.assertEqual(self.client.post(PATH, headers=HEADERS, json=REPORT).status_code, 204)
            for line in (43, 44):
                clock.monotonic.return_value += 60
                report = {"csp-report": REPORT["csp-report"] | {"line-number": line}}
                self.assertEqual(self.client.post(PATH, headers=HEADERS, json=report).status_code, 204)
        self.assertEqual(len(logs.output), 2)
        self.assertIn(":42", logs.output[0])
        self.assertIn(":43", logs.output[1])
