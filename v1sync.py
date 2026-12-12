"""V1 sync: V1 (the V1 League page, repo H1) is where CAR / COMPONENTS / ENTRY are made. HERV DASH reads them and turns them into
its own (game) terms, so the controllers get them the way they always did (create / proxy ops, groups, schedule). Standard library only.

Preview: V1_SYNC=dry reads V1 the same way but changes nothing here (no plan mode, nothing added or taken out). It only logs and shows
what V1_SYNC=1 would do: how many CAR / COMPONENTS / ENTRY V1 has, and which accounts, proxies and groups would be added or taken out.

Realtime (owner, 2026-12-08): V1 is read every V1_SYNC_S (default 1) seconds at /api/all?hub=1 (no live rows, gzip). V1 answers
304 with no body while nothing changed (ETag), and then nothing is applied here either.

Off unless V1_SYNC=1 (and MIRROR_URL / MIRROR_TOKEN, the same V1 address and token the mirror uses). Every V1_SYNC_S seconds:
GET {MIRROR_URL}/api/all, then

    CAR        (name A, secret B)          -> account   (login = A, password = B, into the encrypted store)
    COMPONENTS (A:B:C:D)                   -> proxy     (ip:port = A:B, login C / D, into the encrypted store)
    ENTRY      (3 CAR + 1 SPARE CAR + 1 COMPONENTS, in a LEAGUE with a number)
                                           -> group     (bundle = league number, session = the ENTRY's number in it,
                                                         accounts = the 3 CAR, spare = its SPARE CAR, proxy = the COMPONENTS' A:B)

V1 is the source: an account, proxy or group that is not in V1 is taken out here. Ban marks, holds and Violet profile links stay
with HERV DASH. The schedule comes from V1 too: /api/all carries V1's PART schedule ("schedule": {"blocks": [...]}) and whose turn it
is in a seat follows it (fleet.set_v1plan). The own 3-shift plan is never used then. When V1 cannot be read (or sends no schedule)
for ALERT_AFTER_S, the owner is told once (Discord webhook + log); the hub keeps the last schedule and decides nothing by itself. Nothing is applied when V1 answers with no CAR at all (a fresh or broken V1 must not empty this side).
An ENTRY in no league does not become a group (V1 takes an ENTRY out of its league into REPAIR when the agent saw a ban).
"""
from __future__ import annotations

import hashlib
from datetime import datetime
import gzip
import json
import os
import threading
import time
import urllib.error
import urllib.request

TIMEOUT_S = 10
FORCE_MAX_AGE_MS = 10 * 60_000   # 단계 바꾸기: a command from V1 is run only this soon after it was given
FORCE_ACTIONS = {                 # V1 stage -> the hub's old test action (CHALLENGE WEEK depends on the state: see _force_one)
    "NEWBIE": "test_new",         # a new slot from the start (first 기량 to 15 again)
    "READY": "mark_wait",         # the first 기량 counts as reached: 72 h from now
    "NEXT": "test_target",        # the 기량 being grown counts as reached: the next one starts
    "FINAL DAY": "test_complete",
}
ALERT_AFTER_S = 60      # V1 not read (or no schedule) this long: the owner is told once (Discord webhook + log), and again when it is back


def _s(v, n=200) -> str:
    return str(v if v is not None else "").strip()[:n]


def translate(data: dict) -> dict:
    """V1's /api/all -> {"accounts": [{id, pw}], "proxies": [{ip, port, user, pw}], "groups": [{bundle, n, accounts, proxy}]}."""
    cars = [c for c in data.get("cars") or [] if isinstance(c, dict) and _s(c.get("name"), 120)]
    comps = {_s(p.get("name")): p for p in data.get("components") or [] if isinstance(p, dict)}
    leagues = {_s(l.get("name")): {"no": l.get("no")} for l in data.get("leagues") or [] if isinstance(l, dict)}   # only the number is kept
    accounts = [{"id": _s(c["name"], 120), "pw": _s(c.get("secret")) or None} for c in cars]
    proxies = []
    for p in comps.values():
        ip, port, user, pw = (_s(p.get(k)) for k in "abcd")
        if ip and port:
            proxies.append({"ip": ip, "port": port, "user": user or None, "pw": pw or None})
    known = {a["id"] for a in accounts}
    groups, seen, skipped = [], set(), []
    for e in data.get("entries") or []:
        if not isinstance(e, dict):
            continue
        lg = leagues.get(_s(e.get("league")))
        try:
            bundle, n = int(lg.get("no")), int(e.get("slot"))     # LEAGUE: its number only, never its name (owner, 2026-12-08)
        except (AttributeError, TypeError, ValueError):
            if _s(e.get("league")):                # in a LEAGUE, but the hub cannot place it (no league number / slot): said, not hidden
                skipped.append(_s(e.get("name"), 40) or "?")
            continue                               # in no LEAGUE (REPAIR, not entered yet): V1 does not want it run
        members = [_s(x, 120) for x in e.get("cars") or []]
        comp = comps.get(_s(e.get("component")))
        if (bundle, n) in seen or len(members) != 3 or not all(m in known for m in members) or comp is None:
            skipped.append(_s(e.get("name"), 40) or f"{bundle}-{n}")     # the hub cannot run it as V1 sent it: shown on the checklist
            continue
        seen.add((bundle, n))
        spare = _s(e.get("spare"), 120)            # the ENTRY's own SPARE CAR (owner, 2026-12-09: ENTRY = 3 CAR + 1 SPARE CAR)
        groups.append({"bundle": bundle, "n": n, "accounts": members, "proxy": f"{_s(comp.get('a'))}:{_s(comp.get('b'))}", "entry": _s(e.get("name"), 120),
                       "spare": spare if spare in known and spare not in members else None,
                       "register": e.get("register") is True})      # V1 PIT: ENTRY 등록 -> the tower creates its profiles (25 an hour)
    groups.sort(key=lambda g: (g["bundle"], g["n"]))
    return {"accounts": accounts, "proxies": proxies, "groups": groups, "skipped": skipped}


class V1Sync:
    def __init__(self, url: str | None, token: str | None, fleet, lock, every_s: float = 15.0, get=None, dry: bool = False) -> None:
        self.url = (url or "").rstrip("/")
        self.token = token or ""
        self.fleet, self.lock = fleet, lock
        self.on_check = None                          # (V1 checkReq list) -> None: COMPONENTS 검사 V1 asked for (PIT 검사 버튼)
        self.every_s = max(1.0, float(every_s))
        self._get = get or self._http_get
        self.last: dict | None = None             # last result, for the log / state
        self.last_error: str | None = None
        self.last_at: float | None = None         # when V1 was last read and applied
        self._secrets_sig: str | None = None      # passwords go to the encrypted store only when they changed
        self._kick = threading.Event()
        self._etag = ""                           # V1's ETag of the last applied read: an unchanged V1 answers 304 with no body
        self._got_tag = ""
        self._since = time.time()                 # failing since (or started at): for the alert
        self.alerted = False
        self.dry = bool(dry)
        self.preview: dict | None = None          # dry: what V1_SYNC=1 would change
        if self.on and not self.dry:
            fleet.plan_mode = True                # whose turn it is comes from V1 only, never from the own plan (fleet.set_v1plan)

    def status(self) -> dict:
        last = self.last or {}
        return {"on": self.on, "dry": self.dry, "preview": self.preview, "lastAt": self.last_at, "error": self.last_error,
                "result": {k: v for k, v in last.items() if isinstance(v, (int, float, str, bool))}}

    def kick(self, *_args) -> None:
        """Read V1 again now (V1 just took ENTRYs out after a ban): the games of those ENTRYs close at once, not after 15 s."""
        self._kick.set()

    def start(self) -> "V1Sync":
        if self.on:
            threading.Thread(target=self._loop, name="v1sync", daemon=True).start()
        return self

    @classmethod
    def from_env(cls, fleet, lock) -> "V1Sync":
        mode = os.environ.get("V1_SYNC", "").strip().lower()
        on = mode in ("1", "true", "on", "dry")
        return cls(os.environ.get("MIRROR_URL", "").strip() if on else None, os.environ.get("MIRROR_TOKEN", "").strip() or None,
                   fleet, lock, float(os.environ.get("V1_SYNC_S", "1") or 1), dry=mode == "dry").start()

    @property
    def on(self) -> bool:
        return bool(self.url) and self.fleet is not None

    def run_once(self) -> dict:
        try:
            self._got_tag = ""
            data = self._get(self.url + "/api/all?hub=1")
            if data is None:                          # 304: V1 is the same as last time, nothing to apply
                if not self.dry:
                    with self.lock:
                        self.fleet.v1_seen(self.fleet._now())
                self.last_at, self.last_error = time.time(), None
                self._since = time.time()
                if self.alerted:
                    self.alerted = False
                    self._tell("HERV DASH: V1 스케줄을 다시 받아요.")
                return {"ok": True, "changed": False, "same": True}
            want = translate(data)
            if self.dry:
                return self._preview(data, want)
            if not want["accounts"]:
                raise ValueError("V1 has no CAR: nothing applied")
            sig = hashlib.sha256(json.dumps([want["accounts"], want["proxies"]], sort_keys=True).encode()).hexdigest()
            with self.lock:
                out = self.fleet.sync_from_v1(want, secrets=sig != self._secrets_sig)
            if "error" in out:
                raise ValueError(out["error"])
            self._secrets_sig = sig
            sched = data.get("schedule") if isinstance(data.get("schedule"), dict) else None
            if sched is None:
                raise ValueError("V1 sent no schedule: the last one is kept")
            with self.lock:                           # V1's PART schedule decides whose turn it is (fleet.set_v1plan)
                self.fleet.set_v1plan(sched.get("blocks") or [], self.fleet._now(), sched.get("now"), entries={
                    _s(e.get("name"), 120): [_s(x, 120) for x in e.get("cars") or []]
                    for e in data.get("entries") or [] if isinstance(e, dict) and _s(e.get("name"), 120)})
                if isinstance(data.get("launchReq"), list):   # PIT LEAGUE "다 켜기" (형, 2026-12-12)
                    self.fleet.force_launch(data["launchReq"], self.fleet._now())
            out = dict(out, plan=len(self.fleet.v1plan["blocks"]), skipped=len(want["skipped"]), skippedNames=", ".join(want["skipped"][:8]))
            self._note_free(data)
            self._note_goals(data)
            if self.on_check is not None and isinstance(data.get("checkReq"), list):
                self.on_check(data["checkReq"])
            self._etag = self._got_tag                # only now: a read that failed to apply is fetched in full again
            self.last, self.last_error, self.last_at = out, None, time.time()
            self._since = time.time()
            if self.alerted:
                self.alerted = False
                self._tell("HERV DASH: V1 스케줄을 다시 받아요.")
            return out
        except Exception as error:      # noqa: BLE001 - V1 being down or odd must never stop the game side
            self.last_error = str(error)[:200]
            if not self.alerted and time.time() - self._since >= ALERT_AFTER_S:
                self.alerted = True        # only told: the hub keeps the last schedule V1 sent and does not decide by itself
                self._tell(f"HERV DASH: V1 스케줄을 {int(time.time() - self._since)}초째 못 받고 있어요 ({self.last_error}). "
                           "허브는 마지막으로 받은 스케줄대로만 해요.")
            return {"error": self.last_error}

    def _note_free(self, data: dict) -> None:
        """V1 SIMULATION 꺼짐 신호 끄기: CAR -> free_until (ISO). Those CARs are not told to close until then (fleet._v1_free)."""
        free = {}
        for c in data.get("cars") or []:
            if isinstance(c, dict) and c.get("free_until"):
                try:
                    free[_s(c.get("name"), 120)] = int(datetime.fromisoformat(str(c["free_until"]).replace("Z", "+00:00")).timestamp() * 1000)
                except ValueError:
                    pass
        with self.lock:
            self.fleet.v1free = free

    def _note_goals(self, data: dict) -> None:
        """V1 counts the stages (owner, 2026-12-09): each CAR comes with goal {"stage", "skill", "level", "missions"}. The hub keeps
        it and makes its own record say the same (farm.follow_v1); 단계 바꾸기 on V1 changes V1's own numbers, so it arrives here too."""
        goals, fresh = {}, {}
        for c in data.get("cars") or []:
            g = c.get("goal") if isinstance(c, dict) else None
            if isinstance(g, dict) and g.get("stage"):
                goals[_s(c.get("name"), 120)] = {"stage": g.get("stage"), "skill": g.get("skill"), "level": g.get("level"), "missions": g.get("missions")}
            f = c.get("force") if isinstance(c, dict) else None
            if isinstance(f, dict) and f.get("to") == "NEWBIE" and f.get("id"):
                fresh[_s(c.get("name"), 120)] = f
        with self.lock:
            fleet = self.fleet
            fleet.v1goals = goals
            fleet.farm.errors_on_hold = fleet.farm.v1 = True
            changed = self._new_slots(fresh)            # before follow_v1: the new slot then gets V1's NEWBIE goal at once
            for login, goal in goals.items():
                pid = (fleet.f["roster"].get(login) or {}).get("profileId")
                a = fleet.farm.s["accounts"].get(str(pid)) if pid is not None else None
                if a is not None and fleet.farm.follow_v1(a, goal):
                    changed = True
            if changed:
                fleet.farm._save_soon()

    def _new_slots(self, forces: dict) -> bool:
        """V1 SIMULATION "NEWBIE" (새 슬롯): V1 already set its numbers back to the start; the hub forgets the 기량 it knew so the
        first one is made new (the old ones would bring their levels back and undo it). The other 단계 바꾸기 need nothing here: they
        come as V1's new goal. Run once per command id, and only while it is fresh (a hub that starts later must not replay old ones)."""
        done = self.fleet.f.setdefault("v1force", {})
        now, changed = self.fleet._now(), False
        for login, f in forces.items():
            if (done.get(login) or {}).get("id") == f["id"]:
                continue
            rec = {"id": f["id"], "to": "NEWBIE", "t": now}
            try:
                at = int(datetime.fromisoformat(str(f.get("at")).replace("Z", "+00:00")).timestamp() * 1000)
            except (TypeError, ValueError):
                at = 0
            pid = (self.fleet.f["roster"].get(login) or {}).get("profileId")
            # its record by profile, and any other record of the same CAR (a profile that was not matched a moment ago, an older one)
            mine = [a for k, a in self.fleet.farm.s["accounts"].items() if k == str(pid) or a.get("name") == login]
            if abs(now - at) > FORCE_MAX_AGE_MS:
                rec["err"] = "old"
            elif not mine:
                rec["err"] = "no record"               # nothing made for it here: it starts from the start anyway
            else:
                for a in mine:
                    self.fleet.farm.new_slot(a)
                rec["ok"] = True
                changed = True
            done[login] = rec
            print("v1sync force: " + json.dumps({"car": login, **rec}, ensure_ascii=False), flush=True)
        return changed

    def _apply_force(self, data: dict) -> int:
        """단계 바꾸기 (V1 PIT): V1 puts {"id", "to", "at"} on a CAR, the hub carries it out once with the old test actions. The hub
        decides nothing: it only maps the V1 stage onto its own state. A command older than FORCE_MAX_AGE_MS is not run (a fresh hub
        state must not replay old ones)."""
        done = self.fleet.f.setdefault("v1force", {})
        n = 0
        for c in data.get("cars") or []:
            f = c.get("force") if isinstance(c, dict) else None
            name = _s(c.get("name"), 120) if isinstance(c, dict) else ""
            if not isinstance(f, dict) or not name or not f.get("id") or (done.get(name) or {}).get("id") == f["id"]:
                continue
            rec = {"id": f["id"], "to": f.get("to"), "t": self.fleet._now()}
            try:
                at = int(datetime.fromisoformat(str(f.get("at")).replace("Z", "+00:00")).timestamp() * 1000)
            except (TypeError, ValueError):
                at = 0
            if abs(self.fleet._now() - at) > FORCE_MAX_AGE_MS:
                rec["err"] = "old"
            else:
                rec.update(self._force_one(name, f.get("to")))
            done[name] = rec
            n += 1
            print("v1sync force: " + json.dumps({"car": name, **rec}, ensure_ascii=False), flush=True)
        return n

    def _force_one(self, login: str, to) -> dict:
        with self.lock:
            ent = self.fleet.f["roster"].get(login) or {}
            pid = ent.get("profileId")
            a = self.fleet.farm.s["accounts"].get(str(pid)) if pid is not None else None
            if a is None:
                return {"err": "not started yet"}
            if to == "CHALLENGE WEEK":
                action = "test_ready" if a["state"] == "WAIT" else "mark_on"
            else:
                action = FORCE_ACTIONS.get(to)
            if not action:
                return {"err": "unknown stage"}
            got = self.fleet.farm.account_action({"id": a["id"], "action": action})
            if got.get("error"):
                return {"err": str(got["error"])[:80], "action": action}
            a["activity"] = "idle"            # the game that runs it gets its new task with its next report
            return {"ok": True, "action": action}

    def _preview(self, data: dict, want: dict) -> dict:
        """V1_SYNC=dry: what V1_SYNC=1 would change here. Nothing is applied."""
        with self.lock:
            f = self.fleet.f
            have_acc = set(f["roster"])
            have_px = set(f["proxyPool"])
            have_g = {(g["bundle"], g["n"]): g for g in f["groups"]}
        want_acc = {a["id"] for a in want["accounts"]}
        want_px = {f"{p['ip']}:{p['port']}" for p in want["proxies"]}
        want_g = {(g["bundle"], g["n"]): g for g in want["groups"]}
        name = lambda k: f"{k[0]}-{k[1]}"
        sched = data.get("schedule") if isinstance(data.get("schedule"), dict) else {}
        out = {
            "v1": {"cars": len(data.get("cars") or []), "components": len(data.get("components") or []),
                   "entries": len(data.get("entries") or []), "groups": len(want["groups"]),
                   "blocks": len(sched.get("blocks") or []), "repairs": len(data.get("repairs") or [])},
            "hub": {"accounts": len(have_acc), "proxies": len(have_px), "groups": len(have_g)},
            "accountsOut": sorted(have_acc - want_acc), "accountsIn": len(want_acc - have_acc),
            "proxiesOut": sorted(have_px - want_px), "proxiesIn": len(want_px - have_px),
            "groupsOut": [name(k) for k in sorted(set(have_g) - set(want_g))],
            "groupsIn": [name(k) for k in sorted(set(want_g) - set(have_g))],
            "groupsChanged": [name(k) for k in sorted(set(have_g) & set(want_g))
                              if have_g[k]["accounts"] != want_g[k]["accounts"] or have_g[k]["proxy"] != want_g[k]["proxy"]],
            "blocked": None if want["accounts"] else "V1 has no CAR: V1_SYNC=1 would apply nothing",
        }
        changed = out != self.preview
        self.preview = out
        self.last, self.last_error, self.last_at = {"dry": True}, None, time.time()
        self._since = time.time()
        if changed:
            counts = {k: (len(v) if isinstance(v, list) else v) for k, v in out.items()}
            print("v1sync preview counts: " + json.dumps(counts, ensure_ascii=False), flush=True)
            print("v1sync preview groups: " + json.dumps({k: out[k] for k in ("groupsOut", "groupsIn", "groupsChanged", "proxiesOut")}, ensure_ascii=False)[:4000], flush=True)
            print("v1sync preview accountsOut: " + json.dumps(out["accountsOut"], ensure_ascii=False)[:12000], flush=True)
        return {"dry": True}

    def _tell(self, text: str) -> None:
        print("v1sync alert: " + text, flush=True)
        hook = getattr(self.fleet, "hook", None)
        try:
            if hook is not None:
                hook.send(text)
        except Exception:               # noqa: BLE001
            pass

    def _http_get(self, url: str):
        req = urllib.request.Request(url, method="GET", headers={"Accept-Encoding": "gzip"})
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        if self._etag and not self.dry:
            req.add_header("If-None-Match", self._etag)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                raw = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                self._got_tag = resp.headers.get("ETag") or ""
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as error:
            if error.code == 304:
                return None
            raise

    def _loop(self) -> None:
        while True:
            out = self.run_once()
            if out.get("error") or out.get("changed"):
                print("v1sync: " + json.dumps(out, ensure_ascii=False)[:300], flush=True)
            self._kick.wait(self.every_s)
            self._kick.clear()
