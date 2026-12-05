"""Fleet layer for the Violet farm dashboard: PCs x sessions x 3-account shifts. Standard library only.

Model
  PC        one computer running Violet (lua/farm_controller.lua with PC_ID = n). Has `sessions` slots.
  slot      "pc-n" (1-1 .. 1-10). Runs at most ONE game client at a time and owns a team of 3 accounts.
  shift     the slot's 24 h are tiled by its 3 accounts, one block each. Block lengths change every day
            (about 8 h on average, 5.5 h .. 10.5 h), but every account's weekly total is exactly 56 h and
            its start time stays near the same hour of the day. Small random gaps (0..15 min) at both ends
            of a block make the log-in / log-out times look less machine-made.
  roster    imported accounts. ONLY the login id and the proxy host:port are kept; passwords never reach
            this server (the dashboard strips them in the browser, and this code ignores them anyway).

The per-account life cycle (NEW -> leveling -> WAIT -> ON ...) stays in farm.FarmStore; this layer decides
WHEN an account runs and tells a client on the right PC to launch it (core.game_profiles.launch).
"""
from __future__ import annotations

import random
import re
import secrets
from functools import lru_cache

HOUR = 3_600_000
DAY = 24 * HOUR
WEEK = 7 * DAY
PER_SLOT = 3
SIGMA_MS = HOUR                  # typical day-to-day change of a block length
PEAK_MS = int(2.5 * HOUR)        # no block deviates more than this from 8 h
GAP_MAX_MS = 15 * 60_000
ALIVE_MS = 30_000                # a client counts as alive if it reported within this time
LAUNCH_RETRY_MS = 120_000
MAX_OPS = 5                      # Violet allows 5 requests at once, then 1 per second
MAX_PROFILES = 600
MAX_ROSTER = 5000
PROXY_RE = re.compile(r"^[A-Za-z0-9.\-]{1,100}:\d{1,5}$")


# ---------------------------------------------------------------------------- schedule maths (pure)
@lru_cache(maxsize=512)
def week_plan(seed: str):
    """(durations, gaps) for one week. durations[d][i] in ms, each day sums to DAY, each column to 7*DAY/3."""
    rng = random.Random(seed)
    x = [[rng.gauss(0, 1) for _ in range(PER_SLOT)] for _ in range(7)]
    row = [sum(r) / PER_SLOT for r in x]
    col = [sum(x[d][i] for d in range(7)) / 7 for i in range(PER_SLOT)]
    grand = sum(row) / 7
    n = [[x[d][i] - row[d] - col[i] + grand for i in range(PER_SLOT)] for d in range(7)]  # rows AND columns sum to 0
    rms = (sum(v * v for r in n for v in r) / (7 * PER_SLOT)) ** 0.5 or 1.0
    scale = SIGMA_MS / rms
    peak = max(abs(v) for r in n for v in r) * scale
    if peak > PEAK_MS:
        scale *= PEAK_MS / peak
    base = DAY // PER_SLOT
    dur, gaps = [], []
    for d in range(7):
        d0 = base + round(n[d][0] * scale)
        d1 = base + round(n[d][1] * scale)
        dur.append((d0, d1, DAY - d0 - d1))
        gaps.append([(rng.randint(0, GAP_MAX_MS), rng.randint(0, GAP_MAX_MS)) for _ in range(PER_SLOT)])
    return tuple(dur), tuple(tuple(g) for g in gaps)


def windows(seed: str, offset: int, lo: int, hi: int) -> list:
    """Every run window (member index, start, end) in epoch ms that overlaps [lo, hi)."""
    out = []
    for w in range((lo - offset) // WEEK, (hi - offset) // WEEK + 1):
        dur, gaps = week_plan(f"{seed}:{w}")
        for d in range(7):
            cum = 0
            for i in range(PER_SLOT):
                start = offset + w * WEEK + d * DAY + cum + gaps[d][i][0]
                end = offset + w * WEEK + d * DAY + cum + dur[d][i] - gaps[d][i][1]
                if end > lo and start < hi and end > start:
                    out.append((i, start, end))
                cum += dur[d][i]
    return out


def locate(seed: str, offset: int, now: int) -> dict:
    """Which member of the slot is scheduled at `now` (idx None = nobody, in a gap) and the next start."""
    cur = None
    nxt = None
    for i, start, end in windows(seed, offset, now - DAY, now + 2 * DAY):
        if start <= now < end:
            cur = {"idx": i, "start": start, "end": end}
        elif start > now and (nxt is None or start < nxt["start"]):
            nxt = {"idx": i, "start": start, "end": end}
    return {"cur": cur, "next": nxt}


def clean_proxy(value) -> str:
    text = str(value or "").strip()
    return text if PROXY_RE.match(text) else ""


def mask_match(profile_name: str, login: str) -> bool:
    """Violet masks unnamed profiles as 'ab***@example.com'."""
    if "***" not in profile_name or "@" not in profile_name or "@" not in login:
        return False
    head, rest = profile_name.split("***", 1)
    user, domain = login.split("@", 1)
    return user.lower().startswith(head.lower()) and rest.lower() == "@" + domain.lower()


# ---------------------------------------------------------------------------- store layer
class Fleet:
    def __init__(self, farm) -> None:
        self.farm = farm
        f = farm.s.setdefault("fleet", {})
        f.setdefault("seed", secrets.token_hex(8))
        f.setdefault("defaultSessions", 10)
        f.setdefault("pcs", {})          # "1" -> {"sessions": 10, "lastSeen": ms}
        f.setdefault("proxyPool", [])    # "ip:port" labels the dashboard may hand to profiles (never logins or passwords)
        f.setdefault("groups", [])       # {"id","bundle","accounts":[3 logins],"proxy":"ip:port"}: one session = 3 accounts + 1 proxy
        f.setdefault("groupMode", False)
        f.setdefault("roster", {})       # login -> {"login", "proxy", "profileId", "match"}
        f.setdefault("order", [])
        f.setdefault("slots", {})        # "1-1" -> {"pc": 1, "n": 1, "offset": ms, "members": [login|None] * 3}
        f.setdefault("profiles", [])     # last list reported by Violet: {"id","name","running","proxyId"}
        f.setdefault("proxies", [])      # {"id","name","ip","port"}
        f.setdefault("issued", {})       # profile id -> {"t": ms}
        self.f = f

    # -------- helpers (lock held by callers)
    def _now(self) -> int:
        return self.farm._now()

    def _save(self) -> None:
        self.farm._save_soon()

    def _slot_seed(self, key: str) -> str:
        return f"{self.f['seed']}:{key}"

    def _ordered_slots(self) -> list:
        return sorted(self.f["slots"].values(), key=lambda s: (s["pc"], s["n"]))

    def _acct(self, login: str):
        ent = self.f["roster"].get(login)
        if not ent or ent.get("profileId") is None:
            return None
        return self.farm.s["accounts"].get(str(ent["profileId"]))

    def _find_member(self, login: str):
        for slot in self.f["slots"].values():
            if login in slot["members"]:
                return slot, slot["members"].index(login)
        return None, None

    def _runnable(self, a) -> bool:
        return bool(a) and a["enabled"] and a["state"] not in ("BANNED", "ERROR")

    # -------- structure
    def ensure_pc(self, pc: int, sessions: int | None = None) -> None:
        key = str(pc)
        if key not in self.f["pcs"]:
            self.f["pcs"][key] = {"sessions": sessions if sessions is not None else self.f["defaultSessions"], "lastSeen": None}
            self.farm._log("info", f"PC{pc} registered ({self.f['pcs'][key]['sessions']} sessions)")
        elif sessions is not None:
            self.f["pcs"][key]["sessions"] = sessions
        self._rebuild_slots()

    def _rebuild_slots(self) -> None:
        want = {}
        for key, pc in self.f["pcs"].items():
            for n in range(1, int(pc["sessions"]) + 1):
                want[f"{key}-{n}"] = (int(key), n)
        for name in list(self.f["slots"]):
            if name not in want:
                del self.f["slots"][name]
        for name, (pc, n) in want.items():
            if name not in self.f["slots"]:
                offset = random.Random(self._slot_seed("off:" + name)).randrange(0, DAY, 15 * 60_000)
                self.f["slots"][name] = {"pc": pc, "n": n, "offset": offset, "members": [None] * PER_SLOT}
        self.assign()

    def assign(self) -> None:
        """Keep existing seats, free seats of removed/banned accounts, fill empty seats from the queue."""
        if self.f["groupMode"]:
            return self._assign_groups()
        roster = self.f["roster"]
        for slot in self.f["slots"].values():
            for i, login in enumerate(slot["members"]):
                if login is None:
                    continue
                a = self._acct(login)
                if login not in roster or (a and a["state"] == "BANNED"):
                    slot["members"][i] = None
        seated = {m for s in self.f["slots"].values() for m in s["members"] if m}
        queue = []
        for login in self.f["order"]:
            if login in seated or login not in roster:
                continue
            a = self._acct(login)
            if a and a["state"] == "BANNED":
                continue
            queue.append(login)
        for slot in self._ordered_slots():
            for i in range(PER_SLOT):
                if slot["members"][i] is None and queue:
                    slot["members"][i] = queue.pop(0)

    def _group_dead(self, g: dict) -> bool:
        """One banned/errored/removed account takes its whole trio (and the proxy) out."""
        for login in g["accounts"]:
            if login not in self.f["roster"]:
                return True
            a = self._acct(login)
            if a and a["state"] in ("BANNED", "ERROR"):
                return True
        return False

    def _assign_groups(self) -> None:
        groups = {g["id"]: g for g in self.f["groups"]}
        used = set()
        for slot in self._ordered_slots():
            g = groups.get(slot.get("group"))
            if g and not self._group_dead(g) and g["id"] not in used:
                slot["members"] = list(g["accounts"]); used.add(g["id"])
            else:
                slot["group"], slot["members"] = None, [None] * PER_SLOT
        free = [g for g in self.f["groups"] if g["id"] not in used and not self._group_dead(g)]
        for slot in self._ordered_slots():
            if slot.get("group") is None and free:
                g = free.pop(0)
                slot["group"], slot["members"] = g["id"], list(g["accounts"])

    def auto_group(self, body: dict) -> dict:
        """Chop unassigned accounts and proxies into complete blocks of `unit` sessions (3 accounts + 1 proxy each)."""
        try:
            unit = int(body.get("unit"))
        except (TypeError, ValueError):
            return {"error": "bad unit"}
        if unit not in (1, 3, 5, 10):
            return {"error": "unit must be 1, 3, 5 or 10"}
        grouped = {a for g in self.f["groups"] for a in g["accounts"]}
        taken = {g["proxy"] for g in self.f["groups"]}
        accts = [x for x in self.f["order"] if x in self.f["roster"] and x not in grouped]
        proxies = [p for p in self.f["proxyPool"] if p not in taken]
        trios = min(len(accts) // PER_SLOT, len(proxies)) // unit * unit
        nxt = max([g["id"] for g in self.f["groups"]] + [0]) + 1
        bundle = max([g["bundle"] for g in self.f["groups"]] + [0]) + 1
        for k in range(trios):
            g = {"id": nxt + k, "bundle": bundle + k // unit, "accounts": accts[k * PER_SLOT:(k + 1) * PER_SLOT], "proxy": proxies[k]}
            self.f["groups"].append(g)
            for login in g["accounts"]:
                self.f["roster"][login]["proxy"] = g["proxy"]
        if trios:
            self.f["groupMode"] = True
        self.assign()
        self.farm._log("info", f"groups: {trios} sessions in blocks of {unit}")
        self._save()
        return {"ok": True, "created": trios, "unit": unit, "leftAccounts": len(accts) - trios * PER_SLOT,
                "leftProxies": len(proxies) - trios, "needAccounts": max(0, unit * PER_SLOT - (len(accts) - trios * PER_SLOT)) if len(accts) - trios * PER_SLOT or trios == 0 else 0}

    def group_action(self, body: dict) -> dict:
        gs = self.f["groups"]
        if body.get("action") == "clear":
            for g in gs:
                for login in g["accounts"]:
                    if login in self.f["roster"]:
                        self.f["roster"][login]["proxy"] = ""
            gs.clear()
            self.f["groupMode"] = False
        elif body.get("action") == "remove_bundle":
            try:
                b = int(body.get("bundle"))
            except (TypeError, ValueError):
                return {"error": "bad bundle"}
            for g in [g for g in gs if g["bundle"] == b]:
                for login in g["accounts"]:
                    if login in self.f["roster"]:
                        self.f["roster"][login]["proxy"] = ""
                gs.remove(g)
        else:
            return {"error": "unknown action"}
        self.assign()
        self._save()
        return {"ok": True, "groups": len(gs)}

    def set_pc(self, body: dict) -> dict:
        try:
            pc = int(body.get("pc"))
        except (TypeError, ValueError):
            return {"error": "bad pc"}
        if not 1 <= pc <= 999:
            return {"error": "pc must be 1..999"}
        if body.get("action") == "delete":
            self.f["pcs"].pop(str(pc), None)
            self._rebuild_slots()
            self.farm._log("info", f"PC{pc} removed")
        else:
            try:
                sessions = int(body.get("sessions"))
            except (TypeError, ValueError):
                return {"error": "bad sessions"}
            if not 0 <= sessions <= 100:
                return {"error": "sessions must be 0..100"}
            self.ensure_pc(pc, sessions)
            self.farm._log("info", f"PC{pc}: {sessions} sessions")
        self._save()
        return {"ok": True}

    def import_roster(self, body: dict) -> dict:
        entries = body.get("accounts")
        if not isinstance(entries, list):
            return {"error": "accounts must be a list"}
        roster, order = self.f["roster"], self.f["order"]
        incoming, added, updated = [], 0, 0
        for e in entries[:MAX_ROSTER]:
            if not isinstance(e, dict):
                continue
            login = str(e.get("id") or "").strip()[:120]     # nothing else is read: passwords are never accepted
            if not login or login in incoming:
                continue
            incoming.append(login)
            has_proxy = "proxy" in e
            proxy = clean_proxy(e.get("proxy"))
            if login in roster:
                if has_proxy and roster[login].get("proxy") != proxy:
                    roster[login]["proxy"] = proxy
                    updated += 1
            else:
                roster[login] = {"login": login, "proxy": proxy, "profileId": None, "match": "none"}
                order.append(login)
                added += 1
        removed = 0
        if body.get("mode") == "replace":
            for login in list(roster):
                if login not in incoming:
                    del roster[login]
                    removed += 1
            order[:] = [x for x in order if x in roster]
        self._match()
        self.assign()
        self.farm._log("info", f"import: {added} added, {updated} updated, {removed} removed")
        self._save()
        return {"ok": True, "added": added, "updated": updated, "removed": removed, "total": len(roster)}

    def set_proxy_pool(self, body: dict) -> dict:
        items = body.get("proxies")
        if not isinstance(items, list):
            return {"error": "proxies must be a list"}
        labels = []
        for raw in items[:2000]:
            label = clean_proxy(raw)
            if label and label not in labels:
                labels.append(label)
        pool, mode = self.f["proxyPool"], body.get("mode")
        if mode == "replace":
            pool[:] = labels
        elif mode == "remove":
            pool[:] = [p for p in pool if p not in labels]
            for ent in self.f["roster"].values():
                if ent.get("proxy") in labels:
                    ent["proxy"] = ""
        else:
            pool.extend(p for p in labels if p not in pool)
        self._save()
        return {"ok": True, "total": len(pool)}

    def roster_action(self, body: dict) -> dict:
        login = str(body.get("login") or "")
        if login not in self.f["roster"]:
            return {"error": "unknown account"}
        if body.get("action") == "remove":
            del self.f["roster"][login]
            self.f["order"] = [x for x in self.f["order"] if x != login]
        elif body.get("action") == "set_proxy":
            if self.f["groupMode"] and any(login in g["accounts"] for g in self.f["groups"]):
                return {"error": "proxy comes from the group"}
            label = clean_proxy(body.get("proxy"))
            if label and label not in self.f["proxyPool"]:
                return {"error": "proxy is not in the list"}
            self.f["roster"][login]["proxy"] = label
        else:
            return {"error": "unknown action"}
        self.assign()
        self._save()
        return {"ok": True}

    def _match(self) -> None:
        profs = self.f["profiles"]
        ids = {p["id"] for p in profs}
        taken = {e["profileId"] for e in self.f["roster"].values() if e.get("profileId") in ids}
        for login in self.f["order"]:
            ent = self.f["roster"].get(login)
            if not ent:
                continue
            if ent.get("profileId") in ids:
                ent["match"] = "ok"
                continue
            ent["profileId"] = None
            free = [p for p in profs if p["id"] not in taken]
            found = [p for p in free if p["name"].lower() == login.lower()] or [p for p in free if mask_match(p["name"], login)]
            if len(found) == 1:
                ent["profileId"], ent["match"] = found[0]["id"], "ok"
                taken.add(found[0]["id"])
            else:
                ent["match"] = "ambiguous" if found else "none"

    # -------- controller API
    def _ingest(self, body: dict) -> int:
        try:
            pc = int(body.get("pc"))
        except (TypeError, ValueError):
            raise ValueError("pc is required")
        if not 1 <= pc <= 999:
            raise ValueError("pc must be 1..999")
        self.ensure_pc(pc)
        self.f["pcs"][str(pc)]["lastSeen"] = self._now()
        return pc

    def hello(self, body: dict) -> dict:
        with self.farm._lock:
            pc = self._ingest(body)
            profs = []
            for p in (body.get("profiles") or [])[:MAX_PROFILES]:
                if isinstance(p, dict) and isinstance(p.get("id"), (int, float)):
                    profs.append({"id": int(p["id"]), "name": str(p.get("name") or "")[:120],
                                  "running": bool(p.get("running")),
                                  "proxyId": int(p["proxyId"]) if isinstance(p.get("proxyId"), (int, float)) else None})
            if profs or body.get("profiles") == []:
                self.f["profiles"] = profs
            proxies = []
            for p in (body.get("proxies") or [])[:MAX_PROFILES]:
                if isinstance(p, dict) and isinstance(p.get("id"), (int, float)):
                    proxies.append({"id": int(p["id"]), "name": str(p.get("name") or "")[:100],
                                    "ip": str(p.get("ip") or "")[:100], "port": int(p.get("port") or 0)})
            if proxies or body.get("proxies") == []:
                self.f["proxies"] = proxies
            self._match()
            self.assign()
            accounts = [{"id": str(e["profileId"]), "name": login} for login, e in self.f["roster"].items()
                        if e.get("profileId") is not None]
            current = body.get("current")
            farm_body = {"current": current, "accounts": accounts, "classes": body.get("classes"),
                         "stage": body.get("stage"), "level": body.get("level"), "profiles": body.get("settingsProfiles")}
            if current is not None:
                a = self.farm.s["accounts"].get(str(current))
                if a is not None:
                    a["pc"] = pc
            res = self.farm.hello(farm_body, decide=lambda aid: self._decide(aid, pc))
            if current is not None and str(current) in self.farm.s["accounts"]:
                self.farm.s["accounts"][str(current)]["pc"] = pc
            self._save()
            return {"cmd": res["cmd"], "ops": self._ops(pc)}

    def report(self, body: dict) -> dict:
        with self.farm._lock:
            pc = self._ingest(body)
            aid = str(body["account"]) if body.get("account") is not None else None
            if aid in self.farm.s["accounts"]:
                self.farm.s["accounts"][aid]["pc"] = pc
            if body.get("event") == "op_result":
                self._op_result(pc, body)
            res = self.farm.report(body, decide=lambda x: self._decide(x, pc))
            self._save()
            return {"cmd": res["cmd"], "ops": self._ops(pc)}

    def _op_result(self, pc: int, body: dict) -> None:
        ok = bool(body.get("ok"))
        name = next((l for l, e in self.f["roster"].items() if e.get("profileId") == body.get("profile")), str(body.get("profile")))
        if ok:
            return
        self.farm._log("warn", f"PC{pc} {body.get('op')} {name} failed: {body.get('error') or '?'}")
        if body.get("error") in ("rate_limited", "busy"):
            self.f["issued"].pop(str(body.get("profile")), None)    # retry on the next report

    # -------- decisions
    def _scheduled(self, login: str):
        """(slot, idx, window or None). window is set only while this account's block is open."""
        slot, idx = self._find_member(login)
        if slot is None:
            return None, None, None
        loc = locate(self._slot_seed(f"{slot['pc']}-{slot['n']}"), slot["offset"], self._now())
        cur = loc["cur"]
        return slot, idx, (cur if cur and cur["idx"] == idx else None)

    def _decide(self, aid: str, pc: int) -> dict:
        farm = self.farm
        farm._sweep_timers()
        a = farm.s["accounts"].get(aid)
        if not a:
            return {"action": "idle", "reason": "unknown_account"}
        if not self._runnable(a):
            a["activity"] = "idle"
            return self._leave(aid, pc)
        slot, idx, win = self._scheduled(a["name"])
        if slot is None:
            a["activity"] = "idle"
            return self._leave(aid, pc, reason="not_seated")
        if win is None:
            if a["activity"] == "resting":
                a["activity"] = "idle"
            return self._leave(aid, pc)
        if a["activity"] == "leveling" and farm._eligible(a):
            return farm._level_cmd(a)
        if farm._eligible(a):
            cmd = farm._start_task(a)
            if cmd:
                return cmd
            return self._leave(aid, pc)     # _start_task marked it ERROR
        if a["state"] == "WAIT" and a["charName"]:
            if a["activity"] != "resting" or a["restUntil"] != win["end"]:
                a.update(activity="resting", restUntil=win["end"],
                         restMinutes=round((win["end"] - self._now()) / 60_000))
            return farm._rest_cmd(a)
        return {"action": "idle", "reason": "waiting"}

    def _alive(self, b: dict, pc: int) -> bool:
        return b.get("pc") == pc and bool(b.get("lastSeen")) and self._now() - b["lastSeen"] < ALIVE_MS

    def _leave(self, aid: str, pc: int, reason: str = "off_shift") -> dict:
        """Not this account's time. Close the client, but never the last client of a PC while a
        scheduled account still has to be launched: that client is the one that launches it."""
        for b in self.farm.s["accounts"].values():
            if b["id"] == aid or not self._alive(b, pc) or not self._runnable(b):
                continue
            _, _, win = self._scheduled(b["name"])
            if win is not None:
                return {"action": "finish", "mode": "terminate", "reason": reason}
        return {"action": "idle", "reason": "keeper"}

    def _proxy_for(self, ent: dict, pid: int):
        label = ent.get("proxy")
        if not label:
            return None
        host, _, port = label.rpartition(":")
        for p in self.f["proxies"]:
            if p["ip"] == host and str(p["port"]) == port:
                prof = next((x for x in self.f["profiles"] if x["id"] == pid), None)
                return p["id"] if not prof or prof.get("proxyId") != p["id"] else None
        return None

    def _ops(self, pc: int) -> list:
        now, ops = self._now(), []
        running = {p["id"]: p["running"] for p in self.f["profiles"]}
        for slot in self._ordered_slots():
            if slot["pc"] != pc:
                continue
            loc = locate(self._slot_seed(f"{slot['pc']}-{slot['n']}"), slot["offset"], now)
            if not loc["cur"]:
                continue
            login = slot["members"][loc["cur"]["idx"]]
            ent = self.f["roster"].get(login) if login else None
            a = self._acct(login) if login else None
            if not ent or not self._runnable(a) or ent.get("profileId") is None:
                continue
            pid = ent["profileId"]
            if running.get(pid) or (a.get("lastSeen") and now - a["lastSeen"] < ALIVE_MS):
                continue
            rec = self.f["issued"].get(str(pid))
            if rec and now - rec["t"] < LAUNCH_RETRY_MS:
                continue
            op = {"op": "launch", "profile": pid}
            proxy_id = self._proxy_for(ent, pid)
            if proxy_id is not None:
                op["proxyId"] = proxy_id
            ops.append(op)
            self.f["issued"][str(pid)] = {"t": now}
            if len(ops) >= MAX_OPS:
                break
        return ops

    # -------- dashboard
    def public_state(self, view: str = "all", pc_sel=None) -> dict:
        with self.farm._lock:
            now = self._now()
            roster, accounts = self.f["roster"], self.farm.s["accounts"]

            def member(login):
                if login is None:
                    return None
                ent = roster.get(login, {})
                a = self._acct(login) or {}
                return {"login": login, "proxy": ent.get("proxy", ""), "profileId": ent.get("profileId"), "match": ent.get("match", "none"),
                        "state": a.get("state"), "activity": a.get("activity"), "level": a.get("level"),
                        "online": bool(a.get("lastSeen") and now - a["lastSeen"] < ALIVE_MS), "waitUntil": a.get("waitUntil"),
                        "enabled": a.get("enabled", True), "note": a.get("note", "")}

            slots = []
            if view in ("all", "part"):
                for slot in self._ordered_slots():
                    key = f"{slot['pc']}-{slot['n']}"
                    seed = self._slot_seed(key)
                    loc = locate(seed, slot["offset"], now)
                    day = [{"idx": i, "start": s, "end": e} for i, s, e in sorted(windows(seed, slot["offset"], now - 6 * HOUR, now + 18 * HOUR), key=lambda w: w[1])]
                    item = {"key": key, "pc": slot["pc"], "n": slot["n"], "members": [member(m) for m in slot["members"]],
                            "cur": loc["cur"], "next": loc["next"], "windows": day}
                    if view == "all" or pc_sel == slot["pc"]:
                        item["span"] = [{"idx": i, "start": s, "end": e} for i, s, e in sorted(windows(seed, slot["offset"], now - 30 * HOUR, now + 30 * HOUR), key=lambda w: w[1])]
                    slots.append(item)
            seated = {m for s in self.f["slots"].values() for m in s["members"] if m}
            queue = [member(x) for x in self.f["order"] if x in roster and x not in seated]
            pcs = []
            for key in sorted(self.f["pcs"], key=int):
                info = self.f["pcs"][key]
                live = sum(1 for b in accounts.values() if self._alive(b, int(key)))
                pcs.append({"pc": int(key), "sessions": info["sessions"], "lastSeen": info.get("lastSeen"), "clients": live})
            counts = {"total": len(roster), "matched": sum(1 for e in roster.values() if e.get("match") == "ok"),
                      "seated": len(seated), "queued": len(queue)}
            out = {"now": now, "pcs": pcs, "slots": slots, "counts": counts, "view": view}
            if view in ("all", "part"):
                out["queue"] = queue[:40]
            if view in ("all", "manage"):
                out["roster"] = [member(x) for x in self.f["order"] if x in roster]
                out["proxyPool"] = list(self.f["proxyPool"])
                seat = {s["group"]: f"{s['pc']}-{s['n']}" for s in self.f["slots"].values() if s.get("group") is not None}
                out["groups"] = [{"id": g["id"], "bundle": g["bundle"], "accounts": g["accounts"], "proxy": g["proxy"],
                                  "dead": self._group_dead(g), "seat": seat.get(g["id"])} for g in self.f["groups"]]
                out["groupMode"] = self.f["groupMode"]
            if view in ("all", "main"):
                allm = [member(x) for x in self.f["order"] if x in roster]
                def cnt(lst):
                    c = {"NEW": 0, "lv": 0, "WAIT": 0, "ON": 0, "ERR": 0}
                    for m in lst:
                        if not m:
                            continue
                        a = m["state"]
                        c["ERR" if a in ("ERROR", "BANNED") else "lv" if m["activity"] == "leveling" else a if a in ("WAIT", "ON") else "NEW"] += 1
                    return c
                out["summary"] = {"accounts": cnt(allm), "queued": len(queue)}
                cards = []
                for p in pcs:
                    sl = [s for s in self._ordered_slots() if s["pc"] == p["pc"]]
                    sq, mem = [], []
                    for s in sl:
                        mm = [member(m) for m in s["members"]]
                        mem += mm
                        loc = locate(self._slot_seed(f"{s['pc']}-{s['n']}"), s["offset"], now)
                        cm = mm[loc["cur"]["idx"]] if loc["cur"] else None
                        sq.append("on" if cm and cm["online"] else "part" if loc["cur"] and cm else "empty")
                    cards.append({"pc": p["pc"], "sq": sq, "counts": cnt(mem), "accounts": sum(1 for m in mem if m)})
                out["pcCards"] = cards
            return out
