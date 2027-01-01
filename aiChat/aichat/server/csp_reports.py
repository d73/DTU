"""Enforced and report-only policies for the aiChat index and local violation intake."""
import json
import logging
import time
from functools import cache
from urllib.parse import urlsplit

from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response

from aichat.common.jsonc import read_jsonc
from aichat.paths import INSTALL_ROOT

REPORT_PATH = "/csp-report"
REPORT_ONLY = "default-src 'self'; style-src 'self'; img-src 'self' data:; report-uri " + REPORT_PATH
MAX_BYTES = 16 * 1024
MAX_REPORTS = 120
DIRECTIVES = frozenset({
    "default-src", "script-src", "script-src-elem", "script-src-attr", "style-src", "style-src-elem",
    "style-src-attr", "img-src", "connect-src", "object-src", "base-uri", "frame-ancestors", "frame-src",
    "font-src", "media-src", "worker-src", "manifest-src", "child-src",
})
log = logging.getLogger(__name__)


def termgrid_port():
    """Only the primary desktop port is approved, not the fallback range."""
    try:
        defaults = read_jsonc(INSTALL_ROOT.parent / "TermGrid/config/default.template.jsonc")
        port = defaults["min_port"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return port if type(port) is int and 1024 <= port <= 65535 else None


def index_policy():
    policy = "script-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
    port = termgrid_port()
    if port is None:
        return policy
    return f"{policy} http://127.0.0.1:{port} http://localhost:{port}"


@cache
def _assets() -> set[str]:
    return {"/" + path.relative_to(INSTALL_ROOT).as_posix()
            for path in (INSTALL_ROOT / "static").rglob("*") if path.suffix in {".js", ".css", ".html"}}


def _location(value: str, origin: str) -> str:
    # Even URL paths can contain message text. Only emit known asset names.
    if value in {"inline", "eval", "wasm-eval", "data", "blob"}:
        return value
    if not value:
        return "unknown"
    url = urlsplit(value)
    if f"{url.scheme}://{url.netloc}" != origin:
        return "external"
    return url.path if url.path == "/" or url.path in _assets() else "local"


def _summary(body: bytearray, origin: str) -> tuple[str, str, str, int]:
    report = json.loads(body)["csp-report"]
    directive = report["effective-directive"]
    blocked = report["blocked-uri"]
    source = report.get("source-file", "")
    line = report.get("line-number", 0)
    if (directive not in DIRECTIVES or not isinstance(blocked, str) or not isinstance(source, str)
            or type(line) is not int or not 0 <= line <= 2**31 - 1):
        raise ValueError
    return directive, _location(blocked, origin), _location(source, origin), line


class ReportCollector:
    """Limit requests per minute and log each signature once per server lifetime."""

    def __init__(self):
        self.start = time.monotonic()
        self.count = 0
        self.seen: set[tuple[str, str, str, int]] = set()

    async def collect(self, request: Request) -> Response:
        headers = request.headers
        origin = "http://" + headers["host"].lower()
        if (headers.getlist("origin") != [origin]
                or headers.getlist("sec-fetch-site") != ["same-origin"]):
            return Response(status_code=403)
        if headers.get("content-type", "").partition(";")[0].lower() != "application/csp-report":
            return Response(status_code=415)

        now = time.monotonic()
        if now - self.start >= 60:
            self.start = now
            self.count = 0
        if self.count >= MAX_REPORTS:
            return Response(status_code=429)
        self.count += 1
        length = headers.get("content-length")
        if length is not None:
            if not length.isdecimal():
                return Response(status_code=400)
            if len(length) > len(str(MAX_BYTES)) or int(length) > MAX_BYTES:
                return Response(status_code=413)
        body = bytearray()
        try:
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BYTES:
                    return Response(status_code=413)
                body.extend(chunk)
            key = _summary(body, origin)
        except (ClientDisconnect, KeyError, TypeError, ValueError, RecursionError):
            return Response(status_code=400)
        if key not in self.seen and len(self.seen) < MAX_REPORTS:
            self.seen.add(key)
            log.warning("CSP report-only: %s %s %s:%d", *key)
        return Response(status_code=204)
