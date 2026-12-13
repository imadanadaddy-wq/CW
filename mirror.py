"""Mirror: send what the controllers report here to a second dashboard as well (V1 League, repo H1). Standard library only.

Off unless MIRROR_URL is set. Every hello / report the server takes is turned into one small row per game (the account's login,
its level and where it stands, the farm's state for it) and the rows are sent in the background every MIRROR_EVERY_S seconds as
POST {MIRROR_URL}/api/feed {"rows": [...]}, with Authorization: Bearer MIRROR_TOKEN.

Nothing here can slow down or break the game side: rows wait in memory (the newest row per game wins) and a failed send is tried
again with the next batch.

Names: the hub keeps the naming table itself (naming.json next to this file, or NAMING_FILE: worker -> RACER, State -> NEWBIE /
READY ..., level -> 퍼포먼스 / 스피드 / 안전; owner, 2026-12-08). It is read again every NAMING_TTL_S, and rows go to V1 already
renamed, in the shape V1 stores (role_label, state_label, level_to ...), so V1 only saves them. Until the table is read, rows wait.

Points: meso and the watched items (scrolls ...) valued in meso at the market price are not sent as meso. They become 점수 with
the rate in naming.json ("points": {"mesoPerPoint", "itemWeight"}).

Pass-through: naming.json may list "pass": [report keys]. Those keys of a controller's report (numbers, short text, true/false)
go along as "x": {...} without any code change, so a new field a controller already sends reaches V1 by editing naming.json only.

Faults: a ban the agent sees never reaches V1 as a ban. The hub turns it into a 고장 signal ("faults": [{car, t, why}], why from
naming.json "fault" by kind, default 고장; the site's ban text is never sent), and a raw state code BANNED goes out as BROKEN
(naming.json "codes"). Report keys or text with ban in them are not passed through. (owner, 2026-12-08)

Realtime (owner, 2026-12-08): sent every MIRROR_EVERY_S (default 1) seconds, gzip. A game's row goes only when something in it
changed (the time aside), and at least every RESEND_S so V1 still sees it alive.

V1 words only (owner, 2026-12-08: V1 talks about car racing, nothing else): a row goes out with V1's own field names - missions
(how many are done), league_no (LEAGUE = where the RACER runs = the old PC number), entry (league-slot), component (the COMPONENTS'
A:B) and points (one number). The meso split and the job never leave the hub. The map and the channel do go (owner, 2026-12-13:
형 wants to see where each RACER really is on V1 LIVE): map_name (Violet's own map name, when it names it), map_id, ch, and ign (the character's name, 형 2026-12-13). The tower's own row is not sent:
the tower works between the hub and the Lua only. V1 is where CAR / COMPONENTS / ENTRY are made: the hub's proxy list is never
pushed to V1 (it came from V1). The account passwords and this server's tokens are never sent.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

AGENTS_EVERY_S = 5      # the agents' status + log lines go to V1 at most this often
RESEND_S = 30          # an unchanged row is still sent this often (V1 sees the game alive)
MAX_PENDING = 2000      # rows kept while the other side is down (one per game, so this is plenty)
TIMEOUT_S = 8
NAMING_TTL_S = 10       # read naming.json again after this long (a small local file)
ROWS_HOLD_S = 30        # V1 refused the rows (HTTP 400): they wait this long before the next try
NAMING_FILE = os.environ.get("NAMING_FILE", "").strip() or os.path.join(os.path.dirname(os.path.abspath(__file__)), "naming.json")
SKILLS = ("perf", "speed", "safety")
MESO_PER_POINT = 10_000  # default rate when naming.json has no "points" section
PASS_MAX = 40            # report keys passed through as "x" at most


def points(naming: dict, meso, items_meso) -> dict:
    """meso + item value (meso) -> 점수, with V1's rate. Whole points, rounded down."""
    pt = naming.get("points") if isinstance(naming.get("points"), dict) else {}
    per = pt.get("mesoPerPoint")
    per = per if isinstance(per, (int, float)) and not isinstance(per, bool) and per > 0 else MESO_PER_POINT
    w = pt.get("itemWeight")
    w = w if isinstance(w, (int, float)) and not isinstance(w, bool) and w >= 0 else 1
    pm = int((_num(meso) or 0) // per)
    pi = int((_num(items_meso) or 0) * w // per)
    return {"points": pm + pi}


def mission_ids(m: dict) -> list:
    """naming.json "missions" ids: the filled boxes as whole numbers (blank or not a number = skipped)."""
    out = []
    for x in (m.get("ids") or [])[:10] if isinstance(m.get("ids"), list) else []:
        t = str(x).strip()
        if t.isdigit() and 0 < int(t) < 10 ** 9:
            out.append(int(t))
    return out


def raw_of(body: dict) -> dict:
    """The plain values of a report (numbers, short text, true/false), for naming.json's "pass" list."""
    out = {}
    for k, v in body.items():
        if len(out) >= 200 or not isinstance(k, str) or len(k) > 40:
            continue
        if isinstance(v, bool) or _num(v) is not None:
            out[k] = v
        elif isinstance(v, str) and len(v) <= 120:
            out[k] = v
    return out


BAN_WORD = re.compile(r"ban|밴", re.I)    # never goes to V1 (owner: V1 only knows 고장)
ACTIVITY = {"leveling": "running"}        # the activity code as V1 gets it (idle / running / resting)
CODES = {"BANNED": "BROKEN"}               # raw state codes renamed before they leave the hub (naming.json "codes" adds to this)
FAULT = "고장"


def passed(naming: dict, row: dict) -> dict | None:
    keys = naming.get("pass") if isinstance(naming.get("pass"), list) else []
    raw = row.get("raw") or {}
    x = {k: raw[k] for k in keys[:PASS_MAX] if isinstance(k, str) and k in raw and not BAN_WORD.search(k)
         and not (isinstance(raw[k], str) and BAN_WORD.search(raw[k]))}
    return x or None


def code(naming: dict, state):
    table = {**CODES, **(naming.get("codes") if isinstance(naming.get("codes"), dict) else {})}
    out = None if state is None else table.get(state, state)
    return CODES.get(state, out) if isinstance(out, str) and BAN_WORD.search(out) else out


def fault(naming: dict, signal: dict) -> dict:
    """An agent's ban signal as V1 gets it: a 고장 with the car and the time. The kind picks the word from naming.json "fault"."""
    table = naming.get("fault") if isinstance(naming.get("fault"), dict) else {}
    why = table.get(signal.get("kind") or "unknown") or table.get("unknown") or FAULT
    if not isinstance(why, str) or BAN_WORD.search(why):
        why = FAULT
    return {"car": signal.get("car"), "t": signal.get("t"), "why": why[:60]}


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def where_of(fleet, login: str | None) -> dict:
    """The account's proxy (ip:port: V1 finds its COMPONENTS by it) and group (bundle-n = V1's league-slot) in the fleet, for the row."""
    if fleet is None or not login:
        return {}
    ent = (fleet.f.get("roster") or {}).get(login) or {}
    g = next((g for g in fleet.f.get("groups") or [] if login in (g.get("accounts") or [])), None)
    return {"proxy": ent.get("proxyFix") or ent.get("proxy") or (g or {}).get("proxy") or None,
            "group": f"{g['bundle']}-{g['n']}" if g else None}


def _label(naming: dict, group: str, key):
    table = naming.get(group) if isinstance(naming.get(group), dict) else {}
    out = None if key is None else table.get(key, key)
    return FAULT if isinstance(out, str) and BAN_WORD.search(out) else out


def _clean(text):
    """A map name as V1 gets it: never with the word ban in it."""
    return None if not isinstance(text, str) or not text or BAN_WORD.search(text) else text


def level_to(naming: dict, row: dict) -> str:
    """Which V1 CAR column the level goes into: always "perf". Owner, 2026-12-13: a CAR levels ONE character (the first), no RUN,
    no 2nd / 3rd 기량, so there is nothing to choose any more."""
    return "perf"


def rename(naming: dict, row: dict) -> dict:
    """A row from row_for, renamed with naming.json, in the shape V1 stores (snake_case, *_label, level_to)."""
    return {
        "name": row["name"], "t": row.get("t"),
        "level": row.get("level"), "level_to": level_to(naming, row) if row.get("level") is not None else None,
        "state": code(naming, row.get("state")), "state_label": _label(naming, "states", row.get("state")),
        "activity": ACTIVITY.get(row.get("activity"), row.get("activity")), "activity_label": _label(naming, "activity", row.get("activity")),
        "stage": row.get("stage"), "stage_label": _label(naming, "stages", row.get("stage")),
        "league_no": row.get("pc"),
        "map_id": row.get("map"), "map_name": _clean(row.get("mapName")), "ch": row.get("ch"),
        "ign": _clean(row.get("charName")),
        **points(naming, row.get("meso"), row.get("itemsMeso")),
        "component": row.get("proxy"), "entry": row.get("group"),
        "x": passed(naming, row),
    }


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
           "charName": str(body.get("charName"))[:30] if isinstance(body.get("charName"), str) and body.get("charName") else None,
           "meso": _num(body.get("meso")), "pc": pc or None, "raw": raw_of(body)}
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
            "skill": a.get("skill") if a.get("goal") else None,   # V1 mode: V1's own 기량 name for the one being leveled
            "cls": (run.get("class") if run else None) or a.get("class"),   # job profile: hub only, never sent to V1
            "quests": sum(1 for v in quests.values() if v == 2),
            "meso": row["meso"] if row["meso"] is not None else _num(a.get("meso")),
            "charName": row["charName"] or (str(a["charName"])[:30] if isinstance(a.get("charName"), str) and a.get("charName") else None),
        })
        last = a.get("lastRun") or {}
        if (row["level"] is None and last.get("doneAt") and abs(row["t"] - int(last["doneAt"])) < 5000
                and _num(body.get("level")) is not None):
            # the report that finished a 21 run: the farm already cleared the level (and may have started the next run), but this level is that
            # run's last one and belongs to its 기량 (found by the old sim, legacy/race-2026-12-12/sim/run_sim.py: the target level never reached V1)
            row.update(level=_num(body.get("level")), run=last.get("n"), runMain=bool(last.get("main")), cls=last.get("class"))
    elif isinstance(body.get("level"), (int, float)):
        row["level"] = _num(body.get("level"))
    return row


class Mirror:
    def __init__(self, url: str | None, token: str | None, every_s: float = 5.0, post=None, get=None) -> None:
        self.url = (url or "").rstrip("/")
        self.token = token or ""
        self.every_s = max(1.0, float(every_s))
        self._post = post or self._http_post
        self._get = get or self._read_naming
        self.naming: dict | None = None           # the hub's naming.json (NAMING_FILE)
        self._naming_at = 0.0
        self._pending: dict[str, dict] = {}
        self._last_sent: dict[str, tuple] = {}    # name -> (row without its time, when sent): unchanged rows wait up to RESEND_S
        self._faults: list = []                   # the agent's ban signals, sent with the next POST as 고장 ("faults"; V1 does 반려 / REPAIR)
        self._checks: list = []                   # COMPONENTS 검사 results V1 asked for (PIT 검사 버튼), sent as "checks"
        self._rows_hold = 0.0                     # V1 refused the rows (400): rows wait until then, 고장 signals do not
        self.on_missions = None                   # naming.json "missions" changed: (ids) -> farm runQuests (server.py)
        self._missions: list | None = None
        self.register_fn = None                   # () -> fleet.v1_register_status(): ENTRY 등록 progress, sent as "register" when it changes
        self._reg_sent: tuple | None = None       # (signature, when sent)
        self.violet_fn = None                     # () -> ["ip:port", ...] Violet's Proxies list, sent as "violet" when it changes
        self._violet_sent: tuple | None = None
        self.agents_fn = None                     # () -> fleet.agents_view(): the agents (one per LEAGUE) and their last log lines, V1 AGENT tab
        self._agents_sent: tuple | None = None
        self.waits_fn = None                      # () -> fleet.v1_waits(): why each RACER whose turn it is does not report (V1 끊김 원인)
        self._waits_sent: tuple | None = None
        self.on_repair = None                     # called when V1 answers that it took ENTRYs out (v1sync reads the new schedule at once)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.sent = 0
        self.last_ok: float | None = None         # when the last POST went through (for the hub page)
        self.last_error: str | None = None
        self._thread = None
        if self.url:
            self._thread = threading.Thread(target=self._loop, name="mirror", daemon=True)
            self._thread.start()

    @classmethod
    def from_env(cls) -> "Mirror":
        return cls(os.environ.get("MIRROR_URL", "").strip() or None, os.environ.get("MIRROR_TOKEN", "").strip() or None,
                   float(os.environ.get("MIRROR_EVERY_S", "1") or 1))

    @property
    def on(self) -> bool:
        return bool(self.url)

    def note(self, row: dict | None) -> None:
        if not self.on or not row or row.get("role") == "tower":     # the tower's row stays in the hub
            return
        with self._lock:
            self._pending[row["name"]] = row
            while len(self._pending) > MAX_PENDING:
                self._pending.pop(next(iter(self._pending)))

    def note_checks(self, results: list) -> None:
        if not self.on or not results:
            return
        with self._lock:
            self._checks = (self._checks + list(results))[-1000:]
        self._wake.set()

    def note_faults(self, signals: list) -> None:
        if not self.on or not signals:
            return
        with self._lock:
            self._faults = (self._faults + [{"car": x.get("car"), "t": x.get("t"), "kind": x.get("kind")} for x in signals])[-500:]
        self._wake.set()                          # a 고장 goes out now, not with the next 5 s batch

    def refresh_naming(self, force: bool = False) -> bool:
        """Read naming.json when it is missing or older than NAMING_TTL_S. A failed read keeps the last table."""
        if not force and self.naming is not None and time.time() - self._naming_at < NAMING_TTL_S:
            return True
        try:
            got = self._get(NAMING_FILE)
            if not isinstance(got, dict):
                raise ValueError("naming is not an object")
            self.naming, self._naming_at = got, time.time()
            self._apply_missions()
            return True
        except Exception as error:          # noqa: BLE001
            self.last_error = "naming: " + str(error)[:180]
            return self.naming is not None

    def _apply_missions(self) -> None:
        """naming.json "missions": {"ids": ["", ""]} -> the 21 run's quest ids (farm runQuests) through on_missions, only when changed.
        Blank boxes = none (the level alone). The ids never go to V1: it only gets how many are done (quests)."""
        if self.on_missions is None:
            return
        m = (self.naming or {}).get("missions")
        if not isinstance(m, dict):
            return
        ids = mission_ids(m)
        if ids != self._missions:
            self._missions = ids
            try:
                self.on_missions(ids)
            except Exception as error:     # noqa: BLE001
                self.last_error = "missions: " + str(error)[:160]

    def flush(self) -> bool:
        if not self.on:
            return True
        if not self.refresh_naming():         # no table yet: rows wait (they could not be renamed)
            return False
        with self._lock:
            if time.time() < self._rows_hold:          # V1 refused the rows a moment ago: they wait (고장 signals still go at once)
                rows = []
            else:
                rows, self._pending = list(self._pending.values()), {}
            faults, self._faults = self._faults, []
            checks, self._checks = self._checks, []
        now = time.time()
        out, sigs = [], {}
        for r in rows:
            row = rename(self.naming, r)
            sig = json.dumps({k: v for k, v in row.items() if k != "t"}, sort_keys=True, ensure_ascii=False)
            was = self._last_sent.get(row["name"])
            if was and was[0] == sig and now - was[1] < RESEND_S:
                continue                     # nothing new in this game since the last send
            out.append(row)
            sigs[row["name"]] = sig
        reg, reg_sig = None, None
        if self.register_fn is not None:
            try:
                reg = self.register_fn()
                reg_sig = json.dumps({k: v for k, v in reg.items() if k != "hour"}, sort_keys=True) + str(reg.get("hour"))
                if self._reg_sent and self._reg_sent[0] == reg_sig and now - self._reg_sent[1] < RESEND_S:
                    reg = None
            except Exception as error:      # noqa: BLE001
                reg, self.last_error = None, "register: " + str(error)[:160]
        vio, vio_sig = None, None
        if self.violet_fn is not None:
            try:
                vio = self.violet_fn()
                vio_sig = json.dumps(vio)
                if not vio or (self._violet_sent and self._violet_sent[0] == vio_sig and now - self._violet_sent[1] < RESEND_S * 10):
                    vio = None
            except Exception as error:      # noqa: BLE001
                vio, self.last_error = None, "violet: " + str(error)[:160]
        ags, ags_sig = None, None
        if self.agents_fn is not None:
            try:
                ags = self.agents_fn()
                ags_sig = json.dumps(ags, sort_keys=True)
                last = self._agents_sent
                if last and (now - last[1] < AGENTS_EVERY_S or (last[0] == ags_sig and now - last[1] < RESEND_S)):
                    ags = None                    # at most every AGENTS_EVERY_S (log lines change all the time), unchanged every 30 s
            except Exception as error:      # noqa: BLE001
                ags, self.last_error = None, "agents: " + str(error)[:160]
        wts, wts_sig = None, None
        if self.waits_fn is not None:
            try:
                wts = self.waits_fn()
                wts_sig = json.dumps(wts, sort_keys=True, ensure_ascii=False)
                last = self._waits_sent
                if last and (now - last[1] < AGENTS_EVERY_S or (last[0] == wts_sig and now - last[1] < RESEND_S)):
                    wts = None                    # like the agents: at most every AGENTS_EVERY_S, unchanged every 30 s
            except Exception as error:      # noqa: BLE001
                wts, self.last_error = None, "waits: " + str(error)[:160]
        if not out and not faults and reg is None and vio is None and not checks and ags is None and wts is None:
            return True
        body = {"rows": out}
        if reg is not None:
            body["register"] = reg
        if faults:
            body["faults"] = [fault(self.naming, x) for x in faults]
        if vio is not None:
            body["violet"] = vio
        if checks:
            body["checks"] = checks
        if ags is not None:
            body["agents"] = ags
        if wts is not None:
            body["waits"] = wts
        try:
            got = self._post(self.url + "/api/feed", body)
            if faults and isinstance(got, dict) and got.get("repairs") and self.on_repair is not None:
                self.on_repair(got["repairs"])
            self.sent += len(out)
            if reg is not None:
                self._reg_sent = (reg_sig, now)
            if vio is not None:
                self._violet_sent = (vio_sig, now)
            if ags is not None:
                self._agents_sent = (ags_sig, now)
            if wts is not None:
                self._waits_sent = (wts_sig, now)
            for name, sig in sigs.items():
                self._last_sent[name] = (sig, now)
            if len(self._last_sent) > MAX_PENDING:
                for name in list(self._last_sent)[: len(self._last_sent) - MAX_PENDING]:
                    del self._last_sent[name]
            self.last_ok, self.last_error = time.time(), None
            return True
        except Exception as error:          # noqa: BLE001 - the other side being down must never reach the game side
            self.last_error = str(error)[:200]
            got = self._refusal(error)
            if faults and got is not None:
                # V1 answered and refused the rows only: it takes the 고장 signals first, on their own (H1 /api/feed), so they are
                # done (its answer says which ENTRYs went to REPAIR). Sent again they would put a CAR 형 has fixed back in REPAIR.
                if got.get("repairs") and self.on_repair is not None:
                    self.on_repair(got["repairs"])
                faults = []
            if got is not None:
                self.last_error = "V1 refused the rows: " + str(got.get("error") or error)[:160]
                self._rows_hold = time.time() + ROWS_HOLD_S     # the same rows again every second would only be refused again
                print("mirror: " + self.last_error, flush=True)
            with self._lock:
                for r in rows:               # keep them for the next try, unless a newer row came meanwhile
                    self._pending.setdefault(r["name"], r)
                self._faults = (faults + self._faults)[-500:]   # a 고장 is never dropped: sent again with the next try
                if got is None:
                    self._checks = (checks + self._checks)[-1000:]   # V1 did not answer: the 검사 results go again
            return False

    @staticmethod
    def _refusal(error) -> dict | None:
        """V1's own answer when it refused the rows of a feed (HTTP 400 with {"ok": false, "error", "repairs"?}), else None (V1 not
        reached, or an answer that is not that one: then nothing of the POST counts as done)."""
        if not isinstance(error, urllib.error.HTTPError) or error.code != 400:
            return None
        try:
            got = json.loads(error.read().decode("utf-8") or "null")
        except Exception:                   # noqa: BLE001
            return None
        return got if isinstance(got, dict) and got.get("ok") is False else None

    def status(self) -> dict:
        with self._lock:
            pending = len(self._pending)
        pt = (self.naming or {}).get("points") if isinstance((self.naming or {}).get("points"), dict) else {}
        return {"on": self.on, "sent": self.sent, "pending": pending, "lastOk": self.last_ok, "error": self.last_error,
                "naming": self.naming is not None, "namingAt": self._naming_at or None,
                "mesoPerPoint": pt.get("mesoPerPoint") or MESO_PER_POINT, "itemWeight": pt.get("itemWeight", 1),
                "pass": len((self.naming or {}).get("pass") or []) if isinstance((self.naming or {}).get("pass"), list) else 0}

    def _http_post(self, url: str, body: dict) -> None:
        data = gzip.compress(json.dumps(body, ensure_ascii=False).encode("utf-8"))
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json", "Content-Encoding": "gzip"})
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            raw = resp.read()
        try:
            return json.loads(raw.decode("utf-8") or "null")
        except ValueError:
            return None

    @staticmethod
    def _read_naming(path: str):
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _loop(self) -> None:
        while True:
            self._wake.wait(self.every_s)
            self._wake.clear()
            self.flush()
