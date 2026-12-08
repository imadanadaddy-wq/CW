"""Item prices for the dashboard, copied about once a day from a public price file. Standard library only.

Source (default): https://maplestory-classic.com/market.json. The site's Free Market page offers that file to developers
("Developers: the same data is available as market.json"), and its terms ask only not to fetch at a rate that affects other
readers. So this module asks at most once per EVERY_MS (a day), waits RETRY_MS after a failure, and never asks twice within
MIN_GAP_MS, also when the dashboard's "fetch now" button is pressed. One request brings every item.

Only the prices are kept (the per-item day-by-day history in the file is dropped). The dashboard names and links the source
next to the numbers. Nothing of ours is sent: a plain GET with a User-Agent that says what it is.

The file is someone else's data: every value is checked and cut to size before it is stored, and a reply that does not
look like the price file never replaces the prices already stored.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request

DEFAULT_URL = "https://maplestory-classic.com/market.json"
SOURCE_PAGE = "https://maplestory-classic.com/market"
SOURCE_NAME = "maplestory-classic.com"
USER_AGENT = "cw-dashboard/1.0 (one price copy a day)"
EVERY_MS = 24 * 3600_000          # a new copy once a day
RETRY_MS = 3600_000               # after a failed try: again an hour later
MIN_GAP_MS = 10 * 60_000          # never two requests closer than this (the manual button included)
TIMEOUT_S = 30
MAX_BYTES = 16 * 1024 * 1024      # the file is about 2 MB; anything far bigger is not it
MAX_ITEMS = 6000
MIN_ITEMS = 20                    # fewer valid items than this: not the price file, keep what we have
NUM_KEYS = ("p", "p25", "p75", "lo", "hi", "sold", "asks", "ask", "sellers")


def _text(v, cap: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", v).strip()[:cap] if isinstance(v, str) else ""


def _num(v):
    """A price / count from the file: a finite number 0..1e13, whole numbers as int; anything else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if not 0 <= v <= 1e13:
        return None
    return int(v) if float(v).is_integer() else round(float(v), 2)


def clean_items(raw) -> list:
    """The items of the price file, checked: name + median price required, everything else optional."""
    out = []
    if not isinstance(raw, list):
        return out
    for it in raw:
        if not isinstance(it, dict):
            continue
        name, price = _text(it.get("n"), 80), _num(it.get("p"))
        if not name or price is None:
            continue
        row = {"n": name, "p": price}
        slug = _text(it.get("s"), 80)
        if re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug or ""):
            row["s"] = slug
        cat = _text(it.get("k"), 30)
        if cat:
            row["k"] = cat
        for key in NUM_KEYS[1:]:
            v = _num(it.get(key))
            if v is not None:
                row[key] = v
        last = _text(it.get("last"), 32)
        if re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:.+\-Z]{0,24}", last or ""):
            row["last"] = last
        unit = _text(it.get("u"), 12)
        if unit:
            row["u"] = unit
        out.append(row)
        if len(out) >= MAX_ITEMS:
            break
    return out


def http_get(url: str) -> bytes:
    """One GET of the price file. https only (http only to this machine, for tests)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")):
        raise ValueError("price file address must be https")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
        if resp.status != 200:
            raise ValueError(f"http {resp.status}")
        body = resp.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("too large")
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            with gzip.GzipFile(fileobj=io.BytesIO(body)) as gz:
                body = gz.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise ValueError("too large")
        return body


class Market:
    def __init__(self, path: str | None, url: str = DEFAULT_URL, fetcher=None, clock=None) -> None:
        self.path, self.url = path, (url or "").strip()
        self._fetch = fetcher or http_get
        self._now = clock or (lambda: int(time.time() * 1000))
        self._lock = threading.Lock()
        self._busy = False
        self._view = None                # (key, etag, body, gzip body)
        self.s = {"v": 1, "fetchedAt": None, "updatedAt": "", "tryAt": 0, "error": "", "items": []}
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, dict) and isinstance(data.get("items"), list):
                    self.s.update({"fetchedAt": data.get("fetchedAt") if isinstance(data.get("fetchedAt"), int) else None,
                                   "updatedAt": _text(data.get("updatedAt"), 40), "items": clean_items(data["items"])})
            except (OSError, ValueError):
                pass                      # unreadable: start empty, the next copy writes it again

    # -------- when
    def _last_ask(self) -> int:
        """When the file was last asked for (a try, or the copy we still hold from before a restart)."""
        return max(self.s["tryAt"] or 0, self.s["fetchedAt"] or 0)

    def due(self, now: int | None = None) -> bool:
        now = self._now() if now is None else now
        if not self.url or self._busy or now - self._last_ask() < MIN_GAP_MS:
            return False
        if self.s["fetchedAt"] is None or now - self.s["fetchedAt"] >= EVERY_MS:
            return not self.s["error"] or now - self.s["tryAt"] >= RETRY_MS
        return False

    def tick(self) -> bool:
        """Called every few minutes by the server: copies the file when a day has passed. True when it asked."""
        if not self.due():
            return False
        self.fetch()
        return True

    def refresh_now(self) -> dict:
        """The dashboard's button. Never closer than MIN_GAP_MS to the last request, whoever made it."""
        now = self._now()
        if not self.url:
            return {"error": "disabled"}
        if self._busy:
            return {"error": "busy"}
        wait = MIN_GAP_MS - (now - self._last_ask())
        if wait > 0:
            return {"error": "too_soon", "waitSec": int(wait / 1000) + 1}
        threading.Thread(target=self.fetch, daemon=True).start()
        return {"ok": True}

    # -------- the copy
    def fetch(self) -> dict:
        with self._lock:
            if self._busy:
                return {"error": "busy"}
            self._busy = True
            self.s["tryAt"] = self._now()
        try:
            data = json.loads(self._fetch(self.url).decode("utf-8"))
            items = clean_items(data.get("items") if isinstance(data, dict) else None)
            if len(items) < MIN_ITEMS:
                raise ValueError("not the price file")
            with self._lock:
                self.s.update({"fetchedAt": self._now(), "updatedAt": _text(data.get("updatedAt"), 40), "items": items, "error": ""})
                self._view = None
            self._save()
            return {"ok": True, "items": len(items)}
        except Exception as exc:            # the network, the site, the file: whatever it is, the stored prices stay
            with self._lock:
                self.s["error"] = (type(exc).__name__ + ": " + str(exc).splitlines()[0] if str(exc) else type(exc).__name__)[:160]
                self._view = None
            return {"error": self.s["error"]}
        finally:
            self._busy = False

    def _save(self) -> None:
        if not self.path:
            return
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({k: self.s[k] for k in ("v", "fetchedAt", "updatedAt", "items")}, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.path)
        except OSError:
            pass                            # not saved: the next server start copies the file again

    # -------- for the dashboard
    def public(self) -> dict:
        s = self.s
        return {"enabled": bool(self.url), "source": SOURCE_NAME, "sourcePage": SOURCE_PAGE, "fetchedAt": s["fetchedAt"],
                "updatedAt": s["updatedAt"], "tryAt": s["tryAt"] or None, "error": s["error"], "busy": self._busy,
                "everyHours": EVERY_MS // 3600_000, "count": len(s["items"]), "items": s["items"]}

    def response(self):
        """(etag, json bytes, gzip bytes) of the price list; built once per change."""
        with self._lock:
            key = (self.s["fetchedAt"], self.s["tryAt"], self.s["error"], self._busy)
            if self._view and self._view[0] == key:
                return self._view[1], self._view[2], self._view[3]
            body = json.dumps(self.public(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            etag = '"' + hashlib.sha1(body).hexdigest()[:20] + '"'
            self._view = (key, etag, body, gzip.compress(body, 5) if len(body) > 600 else None)
            return self._view[1], self._view[2], self._view[3]
