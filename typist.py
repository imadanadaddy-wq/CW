"""Typing rules for the character name (난수.json, kept here as typists.json).

typists.json holds 300 synthetic typists (Dhakal et al., CHI 2018, 136M keystrokes): per-typist rule
numbers in "params" plus one recorded practice session each. The worker Lua (lua/owner/farm_worker_*.lua)
asks POST /api/fleet/typist (or /api/farm/typist) at the start of every character creation and types the
name key by key with the numbers it gets back. Only id, base_mean_iki_ms and params are sent; the
recorded sessions stay on the server.

The same account always gets the same typist (one person per account), unless the body names one:
{"account": "...", "id": 17}.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "typists.json")


class Typists:
    def __init__(self, path: str = DEFAULT_PATH) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._list: list | None = None
        self.error: str | None = None

    def _load(self) -> list:
        with self._lock:
            if self._list is None:
                try:
                    with open(self.path, encoding="utf-8") as handle:
                        raw = json.load(handle)
                    out = []
                    for t in raw.get("typists", []) if isinstance(raw, dict) else []:
                        if isinstance(t, dict) and isinstance(t.get("params"), dict) and isinstance(t.get("base_mean_iki_ms"), (int, float)):
                            out.append({"id": t.get("id", len(out)), "base_mean_iki_ms": t["base_mean_iki_ms"], "params": t["params"]})
                    self._list = out
                    self.error = None if out else "no typists in file"
                except (OSError, ValueError) as exc:     # a missing or broken file: the Lua falls back to its default typist
                    self._list, self.error = [], f"{type(exc).__name__}"
            return self._list

    def count(self) -> int:
        return len(self._load())

    def pick(self, body: dict) -> dict | None:
        items = self._load()
        if not items:
            return None
        want = body.get("id")
        if isinstance(want, int) and not isinstance(want, bool) and 0 <= want < len(items):
            return items[want]
        key = str(body.get("account") or body.get("pc") or "")
        h = int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big")
        return items[h % len(items)]

    def answer(self, body: dict) -> dict:
        t = self.pick(body if isinstance(body, dict) else {})
        if t is None:
            return {"error": "no_typists", "detail": self.error}
        return {"typist": t}
