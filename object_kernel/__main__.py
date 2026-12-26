"""Loopback-only, single operator proof. Never connects to a live DTU service."""
import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .kernel import Kernel
from .packages import DEFAULT, HANDOFF, REVIEW, demo
from .rules import require

STATIC = Path(__file__).with_name("static")


def api(kernel, operation, data):
    if operation == "list":
        return [{"ref": ref, "label": str(o["fields"].get("title") or o["fields"].get("name") or o["fields"].get("workspace") or ref)}
                for ref, o in kernel.store.objects().items()]
    ref = data["ref"]
    if operation == "dump":
        return kernel.dump(ref)
    if operation == "examples":
        obj = kernel.dump(ref)
        extra = {"Job": REVIEW, "Workspace": HANDOFF}[obj["type"]]
        rules = {r["id"]: r for r in obj["definition"]["rules"] + extra}
        return {"rules": list(rules.values())}
    if operation in ("preview", "invoke"):
        return kernel.execute(data, preview=operation == "preview")
    if operation in ("activate", "reset", "undo"):
        return kernel.configure(ref, operation, data["version"], data.get("rules"))
    raise ValueError("Unknown operation")


def checked_api(kernel, operation, data):
    """Only activate the exact draft previewed against the current database."""
    def stamp():
        return (kernel.db.total_changes, kernel.db.execute("PRAGMA data_version").fetchone()[0])

    if operation == "activate":
        saved = getattr(kernel, "draft", None)
        require(saved and saved == (data["ref"], data["version"], data["rules"], stamp()),
                "Preview this draft again before activation")
    result = api(kernel, operation, data)
    if operation == "preview" and "rules" in data:
        kernel.draft = None
        if not result["partial"] and not any(x["decision"] == "DENY" for x in result["before"]):
            kernel.draft = (data["ref"], data["version"], data["rules"], stamp())
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, body, mime, code=200):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        name = self.path.split("?")[0][1:] or "index.html"
        file = STATIC / name
        mime = {".js": "text/javascript", ".html": "text/html", ".css": "text/css"}.get(file.suffix)
        if (self.headers.get("Host") != self.server.host or name not in {"index.html", "inspector.js", "inspector.css"}
                or not mime or not file.is_file()):
            return self.send_error(404)
        self.respond(file.read_bytes(), mime)

    def do_POST(self):
        if (self.headers.get("Host") != self.server.host or
                self.headers.get("Origin") != "http://" + self.server.host or
                self.headers.get_content_type() != "application/json" or not self.path.startswith("/api/")):
            return self.send_error(403)
        try:
            size = int(self.headers["Content-Length"])
            require(0 < size <= 131072, "Invalid length")
            data = json.loads(self.rfile.read(size))
            require(isinstance(data, dict), "Expected object")
            result = checked_api(self.server.kernel, self.path[5:], data)
            self.respond(json.dumps(result).encode(), "application/json")
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "Invalid request"
            self.respond(json.dumps({"error": reason}).encode(), "application/json", 400)


def server(kernel, port=0):
    http = HTTPServer(("127.0.0.1", port), Handler)
    http.host = "127.0.0.1:" + str(http.server_port)
    http.kernel = kernel
    return http


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--database", default=":memory:")
    parser.add_argument("--snapshot", type=Path, help="Copy of profile directory")
    parser.add_argument("--teams", type=Path, help="Copy of teams.jsonc")
    args = parser.parse_args()
    objects = demo()
    if args.snapshot or args.teams:
        require(args.snapshot and args.teams, "Supply both copied inputs")
        from .profile import load_profile
        objects = load_profile(args.snapshot, args.teams)
    db = sqlite3.connect(args.database)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='objects'").fetchone():
        require(not args.snapshot, "Use a new database for each import")
        objects = {}
    with server(Kernel(db, objects, DEFAULT), args.port) as http:
        print("http://" + http.host, flush=True)
        http.serve_forever()


if __name__ == "__main__":
    main()
