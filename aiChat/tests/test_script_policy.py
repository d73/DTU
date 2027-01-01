"""Guard the static page, generated markup and real local startup response."""
import importlib.util
import json
import re
import unittest
from collections import Counter
from contextlib import ExitStack
from html.parser import HTMLParser
from pathlib import Path

from test_readiness import LocalServerTestCase, base_url, reserve_ports

STATIC = Path(__file__).resolve().parents[1] / "static"


class ScriptScan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.counts = Counter()

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "script" and not fields.get("src") and (fields.get("type") or "").lower() != "application/json":
            self.counts["inline script"] += 1
        for name, value in attrs:
            if re.fullmatch(r"on\w+", name):
                self.counts[name] += 1
            if name in ("href", "src", "action", "formaction", "xlink:href") and re.match(
                r"\s*javascript\s*:", value or "", re.IGNORECASE,
            ):
                self.counts["javascript URL"] += 1


def scan_html(html):
    scan = ScriptScan()
    scan.feed(html)
    scan.close()
    return scan.counts


def scan_js(source):
    counts = Counter()
    for match in re.finditer(r"""\.setAttribute\s*\(\s*['"\x60](on\w+)['"\x60]""", source, re.IGNORECASE):
        counts[match[1].lower()] += 1
    for match in re.finditer(r"""['"\x60]\s*javascript\s*:""", source, re.IGNORECASE):
        counts["javascript URL"] += 1
    # Limit attribute checks to markup so callback variables like onOpen
    # don't become hits. Ignore interpolation inside a tag's attributes.
    markup = re.sub(r"\$\{[^{}]*\}", "VALUE", source)
    for match in re.finditer(r"""<[a-z][\w:-]*\b(?:[^>"']|"[^"]*"|'[^']*')*>""", markup, re.IGNORECASE):
        counts.update(scan_html(match[0]))
    return counts


class ScriptPolicyTests(unittest.TestCase):
    def test_session_data_is_inert(self):
        from aichat.server.run import session_bootstrap

        value = '</script><script>bad()</script>&\u2028\u2029'
        html = session_bootstrap(value)
        payload = html.split(">", 1)[1].split("</script>", 1)[0]
        self.assertFalse(set("<>&\u2028\u2029").intersection(payload))
        self.assertEqual(json.loads(payload), value)
        self.assertFalse(scan_html(html))

    def test_standalone_session_readers_agree(self):
        from aichat.server.run import session_bootstrap
        from windows import start_team

        # The two applications also ship independently.
        path = STATIC.parents[1] / "TermGrid/backend/session_token.py"
        spec = importlib.util.spec_from_file_location("termgrid_session", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        valid = "a0" * 32
        for read in (module.read_session_token, start_team.read_session_token):
            self.assertIsNone(read(b"<html></html>"))
            for value in (valid, valid.upper(), valid[:-1], valid + "0", "</script>", valid + '"bad'):
                expected = valid if value == valid else None
                self.assertEqual(read(session_bootstrap(value).encode()), expected)
                self.assertEqual(read(f'window.__SESSION_TOKEN__="{value}";'.encode()), expected)
            self.assertIsNone(read(session_bootstrap(valid).replace("</script>", "").encode()))

    def test_index(self):
        self.assertFalse(scan_html((STATIC / "index.html").read_text("utf8")))

    def test_generated_markup(self):
        totals = Counter()
        for path in STATIC.rglob("*.js"):
            totals.update(scan_js(path.read_text("utf8")))
        self.assertFalse(totals)

    def test_scan_examples(self):
        sample = """node.innerHTML = \x60<button onclick="go()">x</button>\x60;
            node.setAttribute('onload', code); node.href = 'javascript:void(0)';
            const markup = '<script type="module">bad()</script>';"""
        self.assertEqual(scan_js(sample), {"onclick": 1, "onload": 1, "javascript URL": 1, "inline script": 1})
        self.assertFalse(scan_html('<script type="application/json">{}</script><script src="/a.js"></script>'))


class ServedScriptTests(LocalServerTestCase):
    def test_local_index(self):
        with ExitStack() as stack:
            web, mcp = [sock.getsockname()[1] for sock in reserve_ports(stack, 2)]
        server = self.start_server("script-policy", web, mcp)
        self.wait_for_readiness(web, server, 200)
        page = self.client.get(base_url(web))
        self.assertEqual(page.status_code, 200)
        self.assertIn("script-src 'self'", page.headers["content-security-policy"])
        self.assertFalse(scan_html(page.text))
