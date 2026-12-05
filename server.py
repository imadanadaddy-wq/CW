"""Dashboard page and HTTP JSON API. Standard library only.

GET  /                               dashboard page (index.html)
GET  /setup.cmd                      PC setup script download, no token needed
GET  /api/health                     no token needed, used as the deploy health check
GET  /api/ip-api?ip=1.2.3.4          ip-api.com lookup, passed = proxy is false
GET  /api/scamalytics?ip=1.2.3.4     Scamalytics fraud score
GET  /api/proxy-check?ip=1.2.3.4     both
POST /api/proxy-check                {"targets": ["1.2.3.4", "host:port:user:pass", ...]}

Every /api/ route except health requires "Authorization: Bearer <PROXYCHECK_TOKEN>"
when a token is configured. Proxies are accepted only in the POST body so their
credentials never appear in a URL.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from proxycheck import Config, ProxyChecker, load_env_file, validate_public_ip

MAX_TARGETS = 50
MAX_POST_BYTES = 64 * 1024
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
PAGE_SECURITY_POLICY = "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"


def make_handler(checker: ProxyChecker, allow_origin: str | None, token: str | None, page: bytes,
                 setup_script: bytes | None = None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # request lines would otherwise be written to stderr

        def _send_bytes(self, status: int, content_type: str, body: bytes, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            if allow_origin:
                self.send_header("Access-Control-Allow-Origin", allow_origin)
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()
            self.wfile.write(body)

        def _send(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", body)

        def _authorized(self) -> bool:
            if token is None:
                return True
            supplied = self.headers.get("Authorization", "")
            return hmac.compare_digest(supplied.encode("utf-8"), f"Bearer {token}".encode("utf-8"))

        def do_OPTIONS(self):
            self._send(204 if allow_origin else 404, {})

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/":
                return self._send_bytes(200, "text/html; charset=utf-8", page,
                                        {"Content-Security-Policy": PAGE_SECURITY_POLICY})
            if parsed.path == "/setup.cmd" and setup_script is not None:
                # Public on purpose: the script holds no secrets and is fetched on a fresh PC.
                return self._send_bytes(200, "application/octet-stream", setup_script,
                                        {"Content-Disposition": 'attachment; filename="setup.cmd"'})
            if parsed.path == "/api/health":
                return self._send(200, {"ok": True})
            if parsed.path not in ("/api/ip-api", "/api/scamalytics", "/api/proxy-check"):
                return self._send(404, {"error": "not_found"})
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            values = urllib.parse.parse_qs(parsed.query).get("ip", [])
            if len(values) != 1:
                return self._send(400, {"error": "exactly one ip query parameter is required"})
            try:
                ip = validate_public_ip(values[0])
            except ValueError as error:
                return self._send(400, {"error": f"invalid ip: {error}"})
            if parsed.path == "/api/ip-api":
                return self._send(200, checker.check_ip_api(ip=ip))
            if parsed.path == "/api/scamalytics":
                return self._send(200, checker.check_scamalytics(ip))
            return self._send(200, checker.check(ip=ip))

        def do_POST(self):
            if urllib.parse.urlsplit(self.path).path != "/api/proxy-check":
                return self._send(404, {"error": "not_found"})
            if not self._authorized():
                return self._send(401, {"error": "unauthorized"})
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._send(411, {"error": "Content-Length required"})
            if not 0 < length <= MAX_POST_BYTES:
                return self._send(413, {"error": f"body must be 1..{MAX_POST_BYTES} bytes"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._send(400, {"error": "body is not valid JSON"})
            targets = payload.get("targets") if isinstance(payload, dict) else None
            if (not isinstance(targets, list) or not 0 < len(targets) <= MAX_TARGETS
                    or not all(isinstance(t, str) for t in targets)):
                return self._send(400, {"error": f"targets must be a list of 1..{MAX_TARGETS} strings"})
            results = []
            for target in targets:
                try:
                    # wait=True: a batch sleeps through the ip-api.com limit window instead of failing.
                    results.append(checker.check_target(target, wait=True))
                except ValueError as error:
                    results.append({"passed": None, "error": f"invalid_target: {error}"})
            self._send(200, {"results": results})

    return Handler


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main() -> None:
    load_env_file(os.path.join(PROJECT_DIR, ".env"))
    # A hosting platform that injects PORT expects the service on all interfaces.
    platform_port = os.environ.get("PORT", "").strip()
    host = os.environ.get("PROXYCHECK_HOST", "0.0.0.0" if platform_port else "127.0.0.1")
    port = int(platform_port or os.environ.get("PROXYCHECK_PORT", "8787"))
    allow_origin = os.environ.get("PROXYCHECK_ALLOW_ORIGIN", "").strip() or None
    token = os.environ.get("PROXYCHECK_TOKEN", "").strip() or None
    if token is None and not is_loopback(host):
        sys.exit("PROXYCHECK_TOKEN must be set when listening on a non-loopback address: "
                 "without it anyone with the URL can spend the Scamalytics credits.")
    with open(os.path.join(PROJECT_DIR, "index.html"), "rb") as handle:
        page = handle.read()
    setup_path = os.path.join(PROJECT_DIR, "setup.cmd")
    setup_script = None
    if os.path.isfile(setup_path):
        with open(setup_path, "rb") as handle:
            setup_script = handle.read()
    checker = ProxyChecker(Config.from_env())
    server = ThreadingHTTPServer((host, port), make_handler(checker, allow_origin, token, page, setup_script))
    print(f"proxycheck listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
