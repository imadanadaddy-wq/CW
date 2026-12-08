"""Dashboard page and HTTP JSON API. Standard library only (plus `cryptography` for the secret store).

GET  /                    dashboard page (index.html); with FARM_UNLOCK_PATTERN set, only the logo shell (shell.html)
GET  /api/app             the dashboard page itself (token)
POST /api/unlock          {"pattern": "30112"} -> {"token": ...}; 5 wrong tries lock it for 15 minutes
GET  /api/health          no token needed, used as the deploy health check
GET  /api/webhook         Discord webhook status, never the URL (token)
POST /api/webhook         {"action": "set", "url"} | {"action": "clear"} | {"action": "test"} (token)

Every /api/ route except health and unlock requires "Authorization: Bearer <PROXYCHECK_TOKEN>" when a token is configured.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import os
import signal
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from notify import Notifier
from secrets_store import SecretStore

MAX_POST_BYTES = 64 * 1024
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
PAGE_SECURITY_POLICY = ("default-src 'self'; style-src 'unsafe-inline' https://cdn.jsdelivr.net; font-src https://cdn.jsdelivr.net; "
                        "script-src 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
# jsdelivr: only the Pretendard font stylesheet and its font files.
PAGE_HEADERS = {"Content-Security-Policy": PAGE_SECURITY_POLICY, "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"}
REQUEST_TIMEOUT_S = 30                     # a client that opens a connection and then sends nothing does not keep a thread for ever

_ASSETS: dict = {}
# Small images next to server.py, served as they are. The Dockerfile copies files by name: a new one must be added there too.
STATIC_IMAGES = {"/logo.png": ("logo.png", "image/png"), "/hyeong.png": ("hyeong.png", "image/png"),
                 "/favicon.png": ("favicon.png", "image/png"), "/favicon.ico": ("favicon.ico", "image/x-icon")}


def _asset(name: str):
    """A small static file next to server.py (read once)."""
    if name not in _ASSETS:
        try:
            with open(os.path.join(PROJECT_DIR, name), "rb") as handle:
                _ASSETS[name] = handle.read()
        except OSError:
            _ASSETS[name] = None
    return _ASSETS[name]


def load_env_file(path: str) -> None:
    """Load KEY=VALUE lines into os.environ without overriding existing variables."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class Unlocker:
    """Hidden unlock: the page only shows the logo until the right click pattern is posted, then the
    server hands out the access token. Failures are counted globally (not per IP, which a proxy header
    could spoof): MAX_FAILS wrong tries lock every attempt for WINDOW seconds."""

    MAX_FAILS = 5
    WINDOW = 15 * 60

    def __init__(self, pattern: str, clock=None) -> None:
        self._pattern = pattern.encode("utf-8")
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._fails: list = []

    def attempt(self, supplied) -> str:
        """Return "ok", "bad" or "locked"."""
        with self._lock:
            now = self._clock()
            self._fails = [t for t in self._fails if now - t < self.WINDOW]
            if len(self._fails) >= self.MAX_FAILS:
                return "locked"
            if isinstance(supplied, str) and supplied.isdigit() and hmac.compare_digest(supplied.encode("utf-8"), self._pattern):
                self._fails.clear()
                return "ok"
            self._fails.append(now)
            return "bad"


def webhook_action(hook: Notifier, body: dict) -> dict:
    """{"action": "set", "url"} | "clear" | "test". The URL is write-only: no answer ever contains it."""
    action = body.get("action")
    if action == "set":
        res = hook.set_url(body.get("url"))
    elif action == "clear":
        res = hook.clear()
    elif action == "test":
        res = {"ok": True} if hook.send("대시보드 웹훅 테스트 메시지예요.") else {"error": "no webhook configured"}
    else:
        return {"error": "unknown action"}
    return {**res, "webhook": hook.status()}


def make_handler(allow_origin: str | None, token: str | None, page: bytes, unlock: Unlocker | None = None,
                 shell: bytes | None = None, hook: Notifier | None = None):
    class Handler(BaseHTTPRequestHandler):
        timeout = REQUEST_TIMEOUT_S

        def log_message(self, format, *args):
            pass  # request lines would otherwise be written to stderr

        def _send_bytes(self, status: int, content_type: str, body: bytes, extra: dict | None = None, cache: str = "no-store") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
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

        def _read_json_body(self, limit: int = MAX_POST_BYTES):
            """Return the parsed body, or None after already sending the error response."""
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send(411, {"error": "Content-Length required"})
                return None
            if not 0 < length <= limit:
                self._send(413, {"error": f"body must be 1..{limit} bytes"})
                return None
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send(400, {"error": "body is not valid JSON"})
                return None

        def do_OPTIONS(self):
            self._send(204 if allow_origin else 404, {})

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/":
                # With an unlock pattern configured the public page is just the logo; the dashboard
                # itself is only served to a caller that already holds the token (/api/app).
                body = shell if unlock is not None and shell is not None else page
                return self._send_bytes(200, "text/html; charset=utf-8", body, PAGE_HEADERS)
            if path in STATIC_IMAGES:
                name, kind = STATIC_IMAGES[path]
                data = _asset(name)
                if data:
                    return self._send_bytes(200, kind, data, {"Cache-Control": "public, max-age=3600"})
            if path == "/api/health":
                return self._send(200, {"ok": True})
            if path == "/api/app":
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._send_bytes(200, "text/html; charset=utf-8", page, PAGE_HEADERS)
            if path == "/api/webhook" and hook is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                return self._send(200, {"webhook": hook.status()})
            self._send(404, {"error": "not_found"})

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/api/unlock" and unlock is not None:
                payload = self._read_json_body()
                if payload is None:
                    return
                outcome = unlock.attempt(payload.get("pattern") if isinstance(payload, dict) else None)
                if outcome == "ok":
                    return self._send(200, {"token": token or ""})
                return self._send(429 if outcome == "locked" else 403, {"error": outcome})
            if path == "/api/webhook" and hook is not None:
                if not self._authorized():
                    return self._send(401, {"error": "unauthorized"})
                payload = self._read_json_body()
                if payload is None:
                    return
                if not isinstance(payload, dict):
                    return self._send(400, {"error": "body must be a JSON object"})
                return self._send(200, webhook_action(hook, payload))
            self._send(404, {"error": "not_found"})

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
        sys.exit("PROXYCHECK_TOKEN must be set when listening on a non-loopback address.")
    # Point PROXYCHECK_DATA_DIR at a persistent volume so saved secrets survive a redeploy.
    data_dir = os.environ.get("PROXYCHECK_DATA_DIR", "").strip() or PROJECT_DIR
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(PROJECT_DIR, "index.html"), "rb") as handle:
        page = handle.read()
    shell = unlock = None
    pattern = os.environ.get("FARM_UNLOCK_PATTERN", "").strip()
    if pattern.isdigit() and 3 <= len(pattern) <= 16:
        unlock = Unlocker(pattern)
    shell_path = os.path.join(PROJECT_DIR, "shell.html")
    if os.path.isfile(shell_path):
        with open(shell_path, "rb") as handle:
            shell = handle.read()
    store = SecretStore(os.path.join(data_dir, "secrets.enc"), os.environ.get("SECRETS_KEY", "").strip() or token)
    print(f"secrets: ready={store.ready}" + (f" error={store.error}" if store.error else ""), flush=True)
    hook = Notifier(store, os.environ.get("DISCORD_WEBHOOK_URL", ""))
    print(f"discord webhook: set={hook.status()['set']}", flush=True)
    server = ThreadingHTTPServer((host, port), make_handler(allow_origin, token, page, unlock, shell, hook))
    print(f"dashboard listening on http://{host}:{port}", flush=True)

    def stop(signum, frame):       # a redeploy sends SIGTERM
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        hook.flush()
        server.server_close()


if __name__ == "__main__":
    main()
