"""Discord webhook notifications for the DASH farm dashboard (ban reports, mass-ban stop). Standard library only.

The webhook URL is a secret: whoever has it can post into the channel. It comes from the DISCORD_WEBHOOK_URL service variable or
from the encrypted secret store (set on the dashboard); the stored one wins. It is never returned by any API, never logged and
never part of an error text. Only URLs of Discord's own webhook endpoint are accepted, so this can not be pointed at anything else.
Messages are sent by one background thread, so a slow Discord never blocks a controller report.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request

HOOK_RE = re.compile(r"^https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/\d{5,30}/[A-Za-z0-9_\-]{20,200}$")
MISC_KEY = "discordWebhook"
MAX_TEXT = 1900                # Discord: 2000 characters per message
MAX_QUEUE = 100


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):      # the secret URL (and the message) is never re-sent to wherever a redirect points
        return None


def _http_post(url: str, payload: dict, timeout: float = 10.0):
    """(status, retry_after seconds | None). Raises nothing that carries the URL."""
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "DASH-notify/1.0"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as resp:
            return resp.status, None
    except urllib.error.HTTPError as exc:
        retry = None
        try:
            retry = float(exc.headers.get("Retry-After") or 0) or None
        except (TypeError, ValueError):
            pass
        return exc.code, retry


class Notifier:
    def __init__(self, store=None, env_url: str = "", post=None, clock=None) -> None:
        self._store = store                       # SecretStore | None
        self._env = (env_url or "").strip()
        self._post = post or _http_post
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._q: queue.Queue = queue.Queue(MAX_QUEUE)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.ok_at: int | None = None
        self.err: str | None = None
        self.dropped = 0

    # ---- configuration (the URL itself never leaves this class)
    def _url(self) -> str | None:
        stored = self._store.get_misc(MISC_KEY) if self._store is not None and self._store.ready else None
        for url in (stored, self._env):
            if url and HOOK_RE.match(url):
                return url
        return None

    def status(self) -> dict:
        stored = bool(self._store is not None and self._store.ready and self._store.get_misc(MISC_KEY))
        env_bad = bool(self._env) and not HOOK_RE.match(self._env)
        return {"set": self._url() is not None, "source": "store" if stored else "env" if self._env and not env_bad else None,
                "okAt": self.ok_at, "err": "DISCORD_WEBHOOK_URL is not a Discord webhook URL" if env_bad and not stored else self.err,
                "canStore": bool(self._store is not None and self._store.ready)}

    def set_url(self, url) -> dict:
        url = str(url or "").strip()
        if not HOOK_RE.match(url):
            return {"error": "not a Discord webhook URL (https://discord.com/api/webhooks/<id>/<token>)"}
        if self._store is None or not self._store.ready:
            return {"error": "secret store unavailable: set the DISCORD_WEBHOOK_URL service variable instead"}
        if not self._store.set_misc(MISC_KEY, url):
            return {"error": "secret store write failed"}
        self.err = None
        return {"ok": True}

    def clear(self) -> dict:
        if self._store is not None and self._store.ready:
            self._store.set_misc(MISC_KEY, None)
        self.err = None
        return {"ok": True}

    # ---- sending
    def send(self, text: str) -> bool:
        """Queue one message. Never blocks; False when no webhook is configured or the queue is full."""
        if self._url() is None or not text:
            return False
        try:
            self._q.put_nowait(str(text)[:MAX_TEXT])
        except queue.Full:
            self.dropped += 1
            return False
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="notify", daemon=True)
                self._thread.start()
        return True

    def _work(self) -> None:
        while True:
            try:
                text = self._q.get(timeout=30)
            except queue.Empty:
                return                            # idle: the next send() starts a new thread
            try:
                self._deliver(text)
            finally:
                self._q.task_done()

    def _deliver(self, text: str) -> None:
        for attempt in range(2):
            url = self._url()
            if url is None:
                return
            try:
                status, retry = self._post(url, {"content": text, "allowed_mentions": {"parse": []}})
            except Exception as exc:              # network errors: the class name only (a message could carry the URL)
                self.err = f"{type(exc).__name__}"
                return
            if 200 <= status < 300:
                self.ok_at, self.err = self._clock(), None
                return
            self.err = f"HTTP {status}"
            if status == 429 and attempt == 0:
                time.sleep(min(10.0, retry or 2.0))
                continue
            return

    def flush(self, timeout: float = 5.0) -> None:
        """Wait until everything queued so far was handed to Discord (tests, shutdown)."""
        end = time.time() + timeout
        while self._q.unfinished_tasks and time.time() < end:
            time.sleep(0.01)
