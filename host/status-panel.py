#!/usr/bin/env python3
"""Serve the local, read-only sandbox diagnostics page."""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading


HOST_FILES = Path(__file__).resolve().parent
HOST_CHECKS = ("vm", "vm_agent", "orca", "host_proxy", "tunnel_agent")
GUEST_CHECKS = ("tunnel_listener", "nftables.service", "systemd-networkd.service",
                "mihomo.service", "orca-serve.service", "orca_usage", "firewall", "browser")
CHECK_STATES = {"pass", "fail", "unknown", "stopped", "info"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pack_status(environment):
    checks = {}
    for line in sys.stdin:
        columns = line.rstrip("\n").split("\t")
        if len(columns) == 5 and columns[0] == "check":
            _, name, status, value, detail = columns
            if name in HOST_CHECKS + GUEST_CHECKS and status in CHECK_STATES:
                check = {"status": status, "value": value[:160]}
                if name in ("vm_agent", "tunnel_agent") and detail.isascii() and detail.isdecimal():
                    check["pid"] = int(detail)
                checks[name] = check
        elif len(columns) == 2 and columns[0] == "clash":
            result = json.loads(columns[1])
            for name in ("clash_rules", "clash_connections"):
                if name in result:
                    checks[name] = result[name]
    for name in HOST_CHECKS + ("clash_rules", "clash_connections"):
        checks.setdefault(name, {"status": "unknown"})
    stopped = checks["vm"]["status"] == "stopped"
    if stopped:
        for name in ("vm_agent", "tunnel_agent"):
            if checks[name].get("value") in ("unloaded", "not running"):
                checks[name]["status"] = "info"
    for name in GUEST_CHECKS:
        checks.setdefault(name, {"status": "not_run" if stopped else "unknown"})
    return {"environment": environment, "checked_at": now(), "checks": checks}


def serve(state_dir, open_browser):
    nonce = secrets.token_urlsafe(24)
    page = (HOST_FILES / "status-panel.html").read_bytes().replace(b"__PANEL_NONCE__", nonce.encode())
    env = {**os.environ, "SANDBOX_DIAGNOSTIC_STATE_DIR": str(state_dir)}
    lock = threading.Lock()
    commands = {
        "/api/status": (HOST_FILES / "ctl.sh", "status", "--json"),
        "/api/egress": (HOST_FILES / "open-claude-browser.sh", "--egress-json"),
    }

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def log_message(self, *_args):
            pass

        def send_payload(self, status, content_type, content):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; "
                             f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(content)

        def send_json(self, status, payload):
            self.send_payload(status, "application/json; charset=utf-8", json.dumps(payload).encode())

        def do_GET(self):
            if self.headers.get_all("Host") != [host]:
                self.send_json(403, {"error": "forbidden"})
            elif self.path == "/":
                self.send_payload(200, "text/html; charset=utf-8", page)
            else:
                self.send_json(404, {"error": "not_found"})

        def do_POST(self):
            if (self.headers.get_all("Host") != [host]
                    or self.headers.get_all("Origin") != [origin]
                    or self.headers.get_all("X-Panel-Nonce") != [nonce]):
                self.send_json(403, {"error": "forbidden"})
                return
            if self.headers.get_all("Content-Length") not in (None, ["0"]) or self.headers.get("Transfer-Encoding"):
                self.send_json(400, {"error": "invalid_request"})
                return
            command = commands.get(self.path)
            if command is None:
                self.send_json(404, {"error": "not_found"})
                return
            if not lock.acquire(blocking=False):
                self.send_json(409, {"error": "busy"})
                return
            try:
                result = subprocess.run(command, capture_output=True, text=True, env=env, timeout=35, check=True)
                payload = json.loads(result.stdout)
                if not isinstance(payload, dict):
                    raise ValueError("invalid collector response")
                if self.path == "/api/egress":
                    payload["checked_at"] = now()
            except subprocess.TimeoutExpired:
                self.send_json(504, {"error": "timeout"})
            except (OSError, ValueError, subprocess.SubprocessError):
                self.send_json(503, {"error": "collector_unavailable"})
            else:
                self.send_json(200, payload)
            finally:
                lock.release()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        host = f"127.0.0.1:{server.server_port}"
        origin = f"http://{host}"
        print(origin, flush=True)
        if open_browser:
            subprocess.run(["/usr/bin/open", origin], check=False)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state_dir", type=Path, nargs="?", help="deployed state directory containing env.sh")
    parser.add_argument("--no-open", action="store_true", help="print the URL instead of opening a browser")
    parser.add_argument("--pack", metavar="ENVIRONMENT", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.pack:
        print(json.dumps(pack_status(args.pack)))
    elif args.state_dir is None or not (args.state_dir / "env.sh").is_file():
        parser.error("a state directory with env.sh is required")
    else:
        serve(args.state_dir.resolve(), not args.no_open)
