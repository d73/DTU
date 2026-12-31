"""Report failed Chromium asset requests without printing URL queries."""

from urllib.parse import urlsplit


def watch_assets(page):
    def report(request, reason):
        if request.resource_type in {"script", "stylesheet"}:
            print("Failed", request.resource_type, urlsplit(request.url).path, reason, flush=True)

    def response_received(response):
        if response.status >= 400:
            report(response.request, response.status)

    page.on("requestfailed", lambda request: report(request, request.failure))
    page.on("response", response_received)
