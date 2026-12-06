"""Account-cycle brain for the Violet farm controller (lua/farm_controller.lua). Standard library only.

The Lua controller inside each game client only reports its state and executes the command it is
given back. All decisions (which account runs next, which class, when WAIT turns into ON, how long a
rest-run lasts) are made here, so a client restart or an account switch loses nothing.

Account marks   : NEW | ON | WAIT | BANNED | ERROR
Account activity: idle | leveling | resting
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
from typing import Callable

# Classic World: the jobs this farm runs (the owner's list; no magician). A new character is a Beginner - there is no class to pick at
# creation - so a job here only decides WHICH SETTINGS PROFILE plays the character (settings.profileMap: job -> Violet settings
# profile name; without an entry the profile is expected to carry the job's own name). The list Violet's Auto Char panel reports
# (core.autochar.get_classes: GMS class labels) is not used.
CLASSES = ["전사", "씨프", "어쌔신", "궁수"]

DEFAULT_SETTINGS = {
    "targetLevel": 15,
    "runTarget": 21,              # READY (ON) accounts: new character, this level, class chosen by the server and pinned for the run
    "runsPerAccount": 2,          # 21-runs per account: slots 2 and 3 (the 15-level main keeps slot 1). After the last one the account holds
    "waitHours": 72,
    "restMinMinutes": 60,         # single-client mode only (PC_ID = 0): one rest-run of this length
    "restMaxMinutes": 180,
    # fleet mode, per account and per UTC day (the day turns at 00:00 UTC):
    "tailMinMinutes": 60,         # after reaching targetLevel the account plays this much longer (random between the two), then stops
    "tailMaxMinutes": 120,
    "waitDayMinMinutes": 120,     # a WAIT account plays about this much per day (random between the two, fixed per account and day)
    "waitDayMaxMinutes": 240,
    "readyDayHours": 8,           # a READY account (21-run) plays at most this much per day; also the ceiling for a NEW account
    "classMode": "random",        # random | fixed
    "fixedClass": "",
    "excluded": [],
    "profileMap": {},             # job -> settings profile name (default: same as the job's name)
    "finishAction": "terminate",  # terminate | logout | stay
    "maxFails": 3,
}

HARD_ERRORS = {"no_slot", "profile_missing"}
MAX_EVENTS = 300
SAVE_DELAY_S = 2.0            # changes are written at most this long after they happen (and at shutdown)


def _new_account(account_id: str, name: str) -> dict:
    return {
        "id": account_id, "name": name, "enabled": True,
        "state": "NEW", "activity": "idle",
        "class": None, "charName": None, "level": None, "needCreate": True,
        "waitSince": None, "waitUntil": None,
        "restUntil": None, "restMinutes": None, "restDone": False,
        "proxyId": None, "fails": 0, "note": "", "lastSeen": None, "stage": None, "cycles": 0,
        "mainChar": None, "run": None, "runs": 0, "runDone": False,   # 15-level main stays untouched; run = the current 21-run
    }


class FarmStore:
    def __init__(self, path: str | None, minute_ms: int = 60_000, clock: Callable[[], int] | None = None) -> None:
        self._path = path
        self._min = minute_ms
        self._hour = minute_ms * 60
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._lock = threading.RLock()
        self._rng = random.SystemRandom()
        self._timer: threading.Timer | None = None
        self._io_lock = threading.Lock()      # file writes happen outside the state lock
        self._seq = 0
        self._written = 0
        self.persist = {"loaded": False, "writeError": None, "writtenAt": None, "loadError": None}
        self.s = self._load()
        self.probe()

    def probe(self) -> None:
        # Try one real write at start-up so an unwritable volume shows in the log and in /api/health at once.
        if self._path:
            self._write_text(json.dumps(self.s, ensure_ascii=False))

    def _write_text(self, text: str) -> bool:
        try:
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(tmp, self._path)      # atomic: a crash mid-write never corrupts the file
            self.persist["writeError"], self.persist["writtenAt"] = None, self._clock()
            return True
        except OSError as exc:
            msg = f"{type(exc).__name__}: {exc}"
            if msg != self.persist["writeError"]:
                print(f"farm state NOT saved: {msg}", flush=True)
            self.persist["writeError"] = msg
            return False

    # ------------------------------------------------------------------ persistence
    def _load(self) -> dict:
        data: dict = {}
        if self._path:
            try:
                with open(self._path, encoding="utf-8") as handle:
                    data = json.load(handle)
                self.persist["loaded"] = True
            except FileNotFoundError:
                data = {}
            except (OSError, ValueError) as exc:
                # An unreadable or damaged file must not be replaced by an empty one at the next save: keep it under another name.
                data = {}
                keep = f"{self._path}.bad-{int(time.time())}"
                try:
                    os.replace(self._path, keep)
                    print(f"farm state could not be read ({type(exc).__name__}); kept as {os.path.basename(keep)}, starting empty", flush=True)
                except OSError:
                    print(f"farm state could not be read ({type(exc).__name__}) and could not be set aside", flush=True)
                self.persist["loadError"] = type(exc).__name__
        if not isinstance(data, dict):
            data = {}
        data["settings"] = {**DEFAULT_SETTINGS, **(data.get("settings") or {})}
        data["classes"] = list(CLASSES)
        data.pop("classesInit", None)
        st = data["settings"]                     # (a state saved while the list still came from Violet's panel holds GMS labels)
        st["excluded"] = [c for c in st["excluded"] if c in CLASSES] if isinstance(st.get("excluded"), list) else []
        st["fixedClass"] = st["fixedClass"] if st.get("fixedClass") in CLASSES else ""
        st["profileMap"] = {k: str(v) for k, v in st["profileMap"].items() if k in CLASSES and v} if isinstance(st.get("profileMap"), dict) else {}
        data.setdefault("proxies", [])
        data.setdefault("profiles", [])
        data.setdefault("accounts", {})
        data.setdefault("events", [])
        data.setdefault("currentId", None)
        data.setdefault("finishedAt", None)
        if not isinstance(data["accounts"], dict):
            data["accounts"] = {}
        for aid, a in list(data["accounts"].items()):
            if not isinstance(a, dict):
                del data["accounts"][aid]
                continue
            # a file written by an older version lacks the newer keys: fill them in once, here, so no later code can trip over one
            for key, value in _new_account(str(aid), str(a.get("name") or aid)).items():
                a.setdefault(key, value)
            if a["state"] == "ON" and a["activity"] == "leveling" and not a.get("run"):
                a["activity"] = "idle"       # old cycle (ON = level a new character to 15 again): READY now starts a pinned 21-run instead
        return data

    def _save_soon(self) -> None:
        if not self._path or self._timer is not None:
            return
        self._timer = threading.Timer(SAVE_DELAY_S, self._flush)
        self._timer.daemon = True
        self._timer.start()

    def _flush(self) -> None:
        # Only the (fast, C-level) serialisation holds the state lock; the disk write does not, so a slow
        # volume never blocks controller reports or dashboard requests.
        with self._lock:
            self._timer = None
            if not self._path:
                return
            self._seq += 1
            seq, text = self._seq, json.dumps(self.s, ensure_ascii=False)
        with self._io_lock:
            if seq < self._written:
                return                       # a newer snapshot is already on disk
            if self._write_text(text):
                self._written = seq

    def flush_now(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._flush()

    # ------------------------------------------------------------------ helpers (lock held)
    def _now(self) -> int:
        return self._clock()

    def _log(self, level: str, msg: str, account_id: str | None = None) -> None:
        acct = self.s["accounts"].get(account_id) if account_id else None
        self.s["events"].append({"t": self._now(), "level": level, "msg": msg, "account": acct["name"] if acct else None})
        if len(self.s["events"]) > MAX_EVENTS:
            del self.s["events"][: len(self.s["events"]) - MAX_EVENTS]

    def _accounts(self) -> list:
        def key(a: dict):
            text = a["id"]
            return (0, int(text), text) if text.isdigit() else (1, 0, text)
        return sorted(self.s["accounts"].values(), key=key)

    @staticmethod
    def _eligible(a: dict) -> bool:
        return a["enabled"] and a["state"] in ("NEW", "ON") and not a.get("runDone")

    @staticmethod
    def _rest_candidate(a: dict) -> bool:
        return a["enabled"] and a["state"] == "WAIT" and not a["restDone"] and bool(a["charName"])

    def _phase(self) -> str:
        accts = self._accounts()
        if any(a["activity"] == "leveling" or self._eligible(a) for a in accts):
            return "leveling"
        if any(a["activity"] == "resting" or self._rest_candidate(a) for a in accts):
            return "resting"
        return "finished" if accts else "empty"

    def _sweep_timers(self) -> bool:
        now, changed = self._now(), False
        for a in self.s["accounts"].values():
            # a rest-run still in progress keeps the account in WAIT; one whose end time has passed is over (the client that ran it
            # may have closed without ever reporting again), otherwise the account would stay WAIT for ever
            if a["state"] == "WAIT" and a["waitUntil"] and a["waitUntil"] <= now and (a["activity"] != "resting" or (a["restUntil"] or 0) <= now):
                a.update(state="ON", activity="idle", waitSince=None, waitUntil=None, restDone=False, restUntil=None)
                if a["charName"] and not a.get("mainChar"):
                    a["mainChar"] = a["charName"]       # the 15-level main is never played again once the account is READY
                self._log("info", "WAIT -> ON (READY)", a["id"])
                changed = True
        return changed

    def _pick_next(self, current_id: str) -> dict | None:
        accts = self._accounts()
        cur = self.s["accounts"].get(current_id)
        if cur and self._eligible(cur):
            return cur
        for a in accts:
            if self._eligible(a):
                return a
        if cur and self._rest_candidate(cur):
            return cur
        for a in accts:
            if self._rest_candidate(a):
                return a
        return None

    def _choose_class(self) -> str | None:
        st = self.s["settings"]
        if st["classMode"] == "fixed" and st["fixedClass"]:
            return st["fixedClass"]
        pool = [c for c in self.s["classes"] if c not in st["excluded"]]
        return self._rng.choice(pool) if pool else None

    def _profile_for(self, cls: str | None) -> str | None:
        if not cls:
            return None
        return self.s["settings"]["profileMap"].get(cls) or cls

    def _level_cmd(self, a: dict) -> dict:
        run = a.get("run")
        cls = run["class"] if run else a["class"]          # during a run the class comes from the run only: nothing else can change it
        return {"action": "level", "needCreate": bool(a["needCreate"]), "class": cls,
                "profile": self._profile_for(cls), "charName": a["charName"],
                "target": run["target"] if run else self.s["settings"]["targetLevel"]}

    def _rest_cmd(self, a: dict) -> dict:
        return {"action": "rest", "runUntil": a["restUntil"], "class": a["class"],
                "profile": self._profile_for(a["class"]), "charName": a["charName"]}

    def _set_error(self, a: dict, msg: str, hard: bool) -> None:
        a["fails"] += 1
        a["note"] = msg
        a["activity"] = "idle"
        if hard or a["fails"] >= self.s["settings"]["maxFails"]:
            a["state"] = "ERROR"
            self._log("error", f"{msg} -> ERROR (excluded until RESET)", a["id"])
        else:
            self._log("warn", f"{msg} (fail {a['fails']}/{self.s['settings']['maxFails']})", a["id"])

    def _start_task(self, a: dict) -> dict | None:
        if self._eligible(a):
            if a["state"] == "ON":                    # READY: a 21-run on a NEW character; the server picks the job once and it stays
                if not a.get("run"):
                    cls = self._choose_class()
                    if not cls:
                        self._set_error(a, "no class available (check the excluded list / class report)", True)
                        return None
                    if a["charName"] and not a.get("mainChar"):
                        a["mainChar"] = a["charName"]
                    n = a.get("runs", 0) + 1
                    a["run"] = {"n": n, "class": cls, "target": self.s["settings"]["runTarget"], "startedAt": self._now()}
                    a.update({"class": cls, "charName": None, "needCreate": True, "level": None})
                    self._log("info", f"21-run #{n}: class {cls} chosen (pinned until the run ends)", a["id"])
            elif a["needCreate"] or not a["class"]:
                cls = self._choose_class()
                if not cls:
                    self._set_error(a, "no class available (check the excluded list / class report)", True)
                    return None
                a.update({"class": cls, "charName": None, "needCreate": True, "level": None})
            a["activity"] = "leveling"
            self._log("info", f"start leveling (class {a['class']})", a["id"])
            return self._level_cmd(a)
        if self._rest_candidate(a):
            st = self.s["settings"]
            a["restMinutes"] = self._rng.randint(st["restMinMinutes"], max(st["restMinMinutes"], st["restMaxMinutes"]))
            a["restUntil"] = self._now() + a["restMinutes"] * self._min
            a["activity"] = "resting"
            self._log("info", f"start rest-run {a['restMinutes']} min", a["id"])
            return self._rest_cmd(a)
        return None

    def _finish_leveling(self, a: dict) -> None:
        now = self._now()
        a.update(state="WAIT", activity="idle", waitSince=now,
                 waitUntil=now + self.s["settings"]["waitHours"] * self._hour,
                 restDone=False, needCreate=True, fails=0, note="")
        a["cycles"] += 1
        self._log("info", f"level {a['level']} reached -> WAIT for {self.s['settings']['waitHours']}h", a["id"])

    def _finish_run(self, a: dict) -> None:
        """21 reached. While the account has done fewer than runsPerAccount runs the next one starts by itself (a new character in the
        next empty slot, a new class). After the last one the slots are full: the account holds (runDone) until "next_run"."""
        run = a["run"]
        run["doneAt"] = self._now()
        n, most = a.get("runs", 0) + 1, self.s["settings"]["runsPerAccount"]
        a["cycles"] += 1
        if n < most:
            a.update(activity="idle", runDone=False, runs=n, lastRun=run, run=None, fails=0, note="", needCreate=True, charName=None, level=None)
            self._log("info", f"21-run #{run['n']} ({run['class']}) reached level {run['target']} -> next run ({n}/{most} done)", a["id"])
            return
        a.update(activity="idle", runDone=True, runs=n, lastRun=run, run=None, fails=0,
                 note=f"21-run {n}/{most} done - slots full, holding")
        self._log("info", f"21-run #{run['n']} ({run['class']}) reached level {a['level']} -> slots full ({n}/{most}), holding", a["id"])

    @staticmethod
    def _fresh(a: dict) -> None:
        """Back to NEW: nothing of an earlier cycle may stay behind (a pinned run would otherwise send a NEW account to 21)."""
        a.update(state="NEW", activity="idle", fails=0, note="", needCreate=True, waitSince=None, waitUntil=None,
                 restDone=False, restUntil=None, run=None, runDone=False, mainChar=None)

    def _finish_rest(self, a: dict) -> None:
        a.update(activity="idle", restDone=True, restUntil=None)
        self._log("info", "rest-run finished", a["id"])

    def _decide(self, account_id: str) -> dict:
        self._sweep_timers()
        a = self.s["accounts"].get(account_id)
        if not a:
            return {"action": "wait", "sec": 5, "reason": "unknown_account"}
        if a["activity"] == "leveling" and self._eligible(a):
            return self._level_cmd(a)
        if a["activity"] == "resting" and a["state"] == "WAIT" and a["enabled"]:
            if self._now() >= (a["restUntil"] or 0):
                self._finish_rest(a)
            else:
                return self._rest_cmd(a)
        a["activity"] = "idle"
        for _ in range(5):
            nxt = self._pick_next(account_id)
            if nxt is None:
                if not self.s["finishedAt"]:
                    self.s["finishedAt"] = self._now()
                    self._log("info", "all accounts processed -> finished")
                return {"action": "finish", "mode": self.s["settings"]["finishAction"]}
            self.s["finishedAt"] = None
            if nxt["id"] == a["id"]:
                cmd = self._start_task(a)
                if cmd:
                    return cmd
                continue  # _start_task marked it ERROR; pick again
            return {"action": "switch", "to": {"id": nxt["id"], "name": nxt["name"]}, "proxyId": nxt["proxyId"]}
        return {"action": "wait", "sec": 10, "reason": "no_decision"}

    # ------------------------------------------------------------------ API used by the controller
    def decide(self, account_id) -> dict:
        with self._lock:
            cmd = self._decide(str(account_id))
            self._save_soon()
            return cmd

    def hello(self, body: dict, decide: Callable[[str], dict] | None = None) -> dict:
        with self._lock:
            for x in body.get("accounts") or []:
                if not isinstance(x, dict) or x.get("id") is None:
                    continue
                aid = str(x["id"])
                if aid not in self.s["accounts"]:
                    self.s["accounts"][aid] = _new_account(aid, str(x.get("name") or aid))
                    self._log("info", "account registered", aid)
                elif x.get("name"):
                    self.s["accounts"][aid]["name"] = str(x["name"])
            if isinstance(body.get("proxies"), list):
                self.s["proxies"] = [{"id": p.get("id"), "name": str(p.get("name") or p.get("id"))}
                                     for p in body["proxies"] if isinstance(p, dict)]
            if isinstance(body.get("profiles"), list):
                self.s["profiles"] = [str(p) for p in body["profiles"]]
            current = body.get("current")
            aid = str(current) if current is not None else None
            if not aid or aid not in self.s["accounts"]:
                return {"cmd": {"action": "wait", "sec": 5, "reason": "account_not_identified"}}
            a = self.s["accounts"][aid]
            self.s["currentId"] = aid
            a["lastSeen"] = self._now()
            a["stage"] = body.get("stage")
            if isinstance(body.get("level"), (int, float)):
                a["level"] = body["level"]
            cmd = (decide or self._decide)(aid)
            self._save_soon()
            return {"cmd": cmd}

    def report(self, body: dict, decide: Callable[[str], dict] | None = None) -> dict:
        with self._lock:
            aid = str(body["account"]) if body.get("account") is not None else None
            a = self.s["accounts"].get(aid) if aid else None
            if not a:
                return {"cmd": {"action": "wait", "sec": 5, "reason": "unknown_account"}}
            a["lastSeen"] = self._now()
            if body.get("stage"):
                a["stage"] = body["stage"]
            self.s["currentId"] = aid
            event = body.get("event")
            level = body.get("level")
            if event == "heartbeat":
                char = body.get("charName")
                char_ok = not a["charName"] or not char or a["charName"] == char
                if isinstance(level, (int, float)) and char_ok and not (a["needCreate"] and not char):
                    a["level"] = level
                run = a.get("run")
                goal = run["target"] if run else self.s["settings"]["targetLevel"]
                if (a["activity"] == "leveling" and self._eligible(a) and not a["needCreate"] and char_ok
                        and isinstance(level, (int, float)) and level >= goal):
                    self._finish_run(a) if run else self._finish_leveling(a)
                if a["fails"] and a["activity"] != "idle" and body.get("stage") == "FIELD":
                    a["fails"] = 0
            elif event == "char_created":
                a.update(charName=str(body.get("charName") or "")[:64], needCreate=False, level=1)
                if body.get("class") and not a.get("run"):     # a run's class is fixed by the server
                    a["class"] = str(body["class"])[:64]
                self._log("info", f"character created: {a['charName']} ({a['class']})", aid)
            elif event == "unload":                    # the controller script stopped (see on_unload): say why, the game goes on without it
                why = {"disabled": "스크립트가 꺼졌어요", "panic": "패닉 모드", "deleted": "스크립트가 삭제됐어요"}.get(str(body.get("reason")), str(body.get("reason"))[:20])
                prof = str(body.get("profile") or "")[:60]
                self._log("warn", f"루아 중단: {why}" + (f" · 지금 설정 프로필 '{prof}' (이 프로필에 스크립트가 켜져 있는지 확인)" if prof and body.get("reason") == "disabled" else ""), aid)
            elif event == "profile_set":
                a["note"] = f"profile: {str(body.get('profile'))[:100]}"
                self._log("info", f"settings profile applied: {str(body.get('profile'))[:100]}", aid)
            elif event == "error":
                if body.get("code") == "bad_class":       # only a controller older than v0.6.0 passes the job to Violet's Auto Char as a class
                    a["note"] = "old controller script (needs v0.6.0)"
                    self._log("warn", "controller script is older than v0.6.0: it cannot create a Classic character. Replace farm_worker.lua", aid)
                else:
                    self._set_error(a, str(body.get("msg") or body.get("code") or "error")[:300], body.get("code") in HARD_ERRORS)
            elif event == "switch_failed":
                target = self.s["accounts"].get(str(body.get("to")))
                if target:
                    self._set_error(target, f"switch failed: {str(body.get('reason') or '?')[:200]}", False)
                else:
                    self._log("warn", f"switch failed: {str(body.get('reason') or '?')[:200]}", aid)
            cmd = (decide or self._decide)(aid)
            self._save_soon()
            return {"cmd": cmd}

    # ------------------------------------------------------------------ API used by the dashboard
    def public_state(self) -> dict:
        with self._lock:
            if self._sweep_timers():
                self._save_soon()
            state = json.loads(json.dumps(self.s))  # deep copy
            state["now"] = self._now()
            state["phase"] = self._phase()
            return state

    def account_action(self, body: dict) -> dict:
        with self._lock:
            a = self.s["accounts"].get(str(body.get("id")))
            if not a:
                return {"error": "unknown account"}
            action, now = body.get("action"), self._now()
            if action == "mark_wait":
                a.update(state="WAIT", waitSince=now, waitUntil=now + self.s["settings"]["waitHours"] * self._hour,
                         activity="idle", restDone=False)
            elif action == "mark_on":
                if a["charName"] and not a.get("mainChar"):
                    a["mainChar"] = a["charName"]
                a.update(state="ON", waitSince=None, waitUntil=None, activity="idle", needCreate=True)
            elif action == "next_run":
                if a["state"] != "ON":
                    return {"error": "only a READY (ON) account can start a run"}
                if a.get("run") and not a.get("runDone"):
                    return {"error": "a run is in progress: its class stays fixed until it reaches the target"}
                a.update(runDone=False, run=None, activity="idle", note="", needCreate=True, charName=None, level=None)
            elif action == "mark_banned":
                a.update(state="BANNED", activity="idle")
            elif action == "reset":
                self._fresh(a)
            elif action == "enable":
                a["enabled"] = True
            elif action == "disable":
                a.update(enabled=False, activity="idle")
            elif action == "set_proxy":
                raw = body.get("proxyId")
                try:
                    a["proxyId"] = None if raw in (None, "") else int(raw)
                except (TypeError, ValueError):
                    return {"error": "bad proxyId"}
            elif action == "delete":
                del self.s["accounts"][a["id"]]
            else:
                return {"error": "unknown action"}
            self._log("info", f"dashboard: {action}", a["id"])
            self._save_soon()
            return {"ok": True}

    def update_settings(self, body: dict) -> dict:
        with self._lock:
            st = self.s["settings"]

            def num(value, lo, hi, default):
                try:
                    return min(hi, max(lo, round(float(value))))
                except (TypeError, ValueError):
                    return default

            for key, lo, hi in (("targetLevel", 2, 300), ("runTarget", 2, 300), ("runsPerAccount", 1, 10), ("waitHours", 0, 1000), ("restMinMinutes", 1, 1440),
                                ("restMaxMinutes", 1, 1440), ("maxFails", 1, 20), ("tailMinMinutes", 0, 1440), ("tailMaxMinutes", 0, 1440),
                                ("waitDayMinMinutes", 0, 1440), ("waitDayMaxMinutes", 0, 1440), ("readyDayHours", 1, 24)):
                if key in body:
                    st[key] = num(body[key], lo, hi, st[key])
            if body.get("classMode") in ("random", "fixed"):
                st["classMode"] = body["classMode"]
            if "fixedClass" in body:
                st["fixedClass"] = body["fixedClass"] if body["fixedClass"] in CLASSES else ""
            if isinstance(body.get("excluded"), list):
                st["excluded"] = [c for c in CLASSES if c in body["excluded"]]
            if isinstance(body.get("profileMap"), dict):
                st["profileMap"] = {k: str(v).strip()[:100] for k, v in body["profileMap"].items() if k in CLASSES and isinstance(v, str) and v.strip()}
            if body.get("finishAction") in ("terminate", "logout", "stay"):
                st["finishAction"] = body["finishAction"]
            for lo_key, hi_key in (("restMinMinutes", "restMaxMinutes"), ("tailMinMinutes", "tailMaxMinutes"), ("waitDayMinMinutes", "waitDayMaxMinutes")):
                if st[hi_key] < st[lo_key]:
                    st[hi_key] = st[lo_key]
            self._log("info", "settings updated")
            self._save_soon()
            return {"ok": True}
