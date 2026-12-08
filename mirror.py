"""Mirror: send what the controllers report here to a second dashboard as well (H1, the V1 League page). Standard library only.

Off unless MIRROR_URL is set. Every hello / report the server takes is turned into one small row per game (the account's login,
its level and where it stands, the farm's state for it) and the rows are sent in the background every MIRROR_EVERY_S seconds as
POST {MIRROR_URL}/api/feed {"rows": [...]}, with Authorization: Bearer MIRROR_TOKEN.

Nothing here can slow down or break the game side: rows wait in memory (the newest row per game wins) and a failed send is tried
again with the next batch. How the rows are named and shown on the other side (worker -> RACER, levels -> 퍼포먼스 / 스피드 / 안전,
proxy -> COMPONENTS ...) is decided there (H1: naming.json), not here.

Proxies are COMPONENTS on the other side: a row names its account's proxy (ip:port) and group, and the proxy list itself
(ip:port:user:password from the secret store) goes along in the same POST as "components" whenever it changed. The account
passwords and this server's tokens are never sent.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request

MAX_PENDING = 2000      # rows kept while the other side is down (one per game, so this is plenty)
TIMEOUT_S = 8


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def components_from(fleet) -> list:
    """The proxy pool as COMPONENTS: [{"a": ip, "b": port, "c": user, "d": password}]. A proxy without a stored login is left out
    (a COMPONENTS needs all four parts)."""
    sec = getattr(fleet, "sec", None)
    if fleet is None or not sec or not sec.ready:
        return []
    labels = list(dict.fromkeys(list(fleet.f.get("proxyPool") or []) + [g.get("proxy") for g in fleet.f.get("groups") or [] if g.get("proxy")]))
    out = []
    for label in labels:
        cred = sec.proxy_credentials(label) or {}
        ip, _, port = str(label).rpartition(":")
        if ip and port and cred.get("user") and cred.get("pw"):
            out.append({"a": ip, "b": port, "c": cred["user"], "d": cred["pw"]})
    return out


def where_of(fleet, login: str | None) -> dict:
    """The account's proxy (ip:port) and group (bundle-n) in the fleet, for the row."""
    if fleet is None or not login:
        return {}
    ent = (fleet.f.get("roster") or {}).get(login) or {}
    g = next((g for g in fleet.f.get("groups") or [] if login in (g.get("accounts") or [])), None)
    return {"proxy": ent.get("proxyFix") or ent.get("proxy") or (g or {}).get("proxy") or None,
            "group": f"{g['bundle']}-{g['n']}" if g else None,
            "groupAccounts": list(g.get("accounts") or []) if g else None}


def row_for(farm_state: dict, account_id, body: dict, login: str | None = None, pc: int | None = None) -> dict | None:
    """One row for the game that sent `body`. The tower (role = "tower") has no farm account: its row is named by its PC."""
    role = "tower" if body.get("role") == "tower" else "worker"
    a = farm_state.get("accounts", {}).get(str(account_id)) if account_id is not None else None
    if role == "worker" and a is None:
        return None
    name = (f"tower-{pc}" if pc else "tower") if role == "tower" else (login or a.get("name") or str(account_id))
    row = {"name": str(name)[:120], "role": role, "t": int(time.time() * 1000),
           "stage": str(body.get("stage") or "")[:20] or None,
           "ch": _num(body.get("ch")), "map": _num(body.get("map")),
           "mapName": str(body.get("mapName"))[:60] if isinstance(body.get("mapName"), str) else None,
           "meso": _num(body.get("meso")), "pc": pc or None}
    if a is not None:
        run = a.get("run") or {}
        quests = a.get("quests") or {}
        row.update({
            "level": _num(a.get("level")),
            "state": a.get("state"),                 # NEW | WAIT | ON | COMPLETE | BANNED | ERROR
            "activity": a.get("activity"),           # idle | leveling | resting
            "run": run.get("n") if run else None,    # 21 run number (1 = slot 2, 2 = slot 3, 3 = the first character again)
            "runMain": bool(run.get("main")) if run else False,
            "runs": a.get("runs") or 0,              # runs finished in this cycle
            "quests": sum(1 for v in quests.values() if v == 2),
            "meso": row["meso"] if row["meso"] is not None else _num(a.get("meso")),
        })
    elif isinstance(body.get("level"), (int, float)):
        row["level"] = _num(body.get("level"))
    return row


class Mirror:
    def __init__(self, url: str | None, token: str | None, every_s: float = 5.0, post=None) -> None:
        self.url = (url or "").rstrip("/")
        self.token = token or ""
        self.every_s = max(1.0, float(every_s))
        self._post = post or self._http_post
        self._pending: dict[str, dict] = {}
        self._components: list | None = None      # to send with the next POST (only when the list changed)
        self._components_sig: str | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.sent = 0
        self.last_error: str | None = None
        self._thread = None
        if self.url:
            self._thread = threading.Thread(target=self._loop, name="mirror", daemon=True)
            self._thread.start()

    @classmethod
    def from_env(cls) -> "Mirror":
        return cls(os.environ.get("MIRROR_URL", "").strip() or None, os.environ.get("MIRROR_TOKEN", "").strip() or None,
                   float(os.environ.get("MIRROR_EVERY_S", "5") or 5))

    @property
    def on(self) -> bool:
        return bool(self.url)

    def note(self, row: dict | None) -> None:
        if not self.on or not row:
            return
        with self._lock:
            self._pending[row["name"]] = row
            while len(self._pending) > MAX_PENDING:
                self._pending.pop(next(iter(self._pending)))

    def note_components(self, comps: list) -> None:
        if not self.on or not comps:
            return
        sig = json.dumps(comps, sort_keys=True)
        with self._lock:
            if sig != self._components_sig:
                self._components_sig, self._components = sig, comps

    def flush(self) -> bool:
        with self._lock:
            rows, self._pending = list(self._pending.values()), {}
            comps, self._components = self._components, None
        if not rows and comps is None:
            return True
        body = {"rows": rows}
        if comps is not None:
            body["components"] = comps
        try:
            self._post(self.url + "/api/feed", body)
            self.sent += len(rows)
            self.last_error = None
            return True
        except Exception as error:          # noqa: BLE001 - the other side being down must never reach the game side
            self.last_error = str(error)[:200]
            with self._lock:
                for r in rows:               # keep them for the next try, unless a newer row came meanwhile
                    self._pending.setdefault(r["name"], r)
                if comps is not None and self._components is None:
                    self._components = comps
            return False

    def _http_post(self, url: str, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            resp.read()

    def _loop(self) -> None:
        while True:
            self._wake.wait(self.every_s)
            self._wake.clear()
            self.flush()
