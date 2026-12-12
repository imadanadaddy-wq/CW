"""기존 프로필 관리: rename / proxy / settings profile of the Violet game profiles that already exist (game "classic").

Everything here works from what the tower's controller reports through the official Lua SDK (core.game_profiles.list / proxies,
core.profiles.list) and changes profiles only with core.game_profiles.update, carried out by lua/farm_controller.lua (`update` op).
No e-mail, password or proxy login is ever read, shown or sent from here: an `update` op carries a profile id, a name and ids only.

Flow: plan (preview) -> apply (rows are queued) -> ops go out to a controller, at most BURST at once and then one per OP_GAP_MS
(Violet: 5 requests at once, then 1 per second) -> the controller answers -> the NEXT profile list decides: a row is "done" only
when the list shows what was asked. A "timeout" is never sent again by itself: the list is looked at first.
The job, its results and the values to restore on "되돌리기" live in memory only (this server session)."""
import re

GAME = "classic"                 # the owner plays Classic World only: other games' profiles are never listed or touched
OP_GAP_MS = 1_100                # Violet: 5 requests at once, then 1 per second
BURST = 5
MAX_OUT = 10                     # ops handed out and not answered yet (the controller's own queue holds 20)
OP_WAIT_MS = 90_000              # no answer from the controller for this long -> "timeout" (it gives up after 45 s itself)
SETTLE_MS = 3_000                # Violet's list follows a change within about a second: a list older than this proves nothing
BUSY_HOLD_MS = 5_000             # after rate_limited / busy nothing goes out for this long
MAX_TRY = 3                      # rate_limited / busy answers before a row is given up
MAX_BATCH = 500
NAME_MAX = 100
SHARE_MAX = 10
ACTIVE = ("queued", "sent", "verify")
RETRY_LATER = ("rate_limited", "busy", "not_connected")
MASK_RE = re.compile(r"^([^*@\s]*)\*{2,}@([^*@\s]+)$")          # same shape fleet.py reads as "unnamed, shows a masked e-mail"
GROUP_PREFIX_RE = re.compile(r"^\d+-\d+_(.+)$")
GROUP_NAME_RE = re.compile(r"^\d+-\d+-[ABCS]$")        # the dashboard's group slot names (V1: A/B/C, S = the ENTRY's SPARE CAR)

ERR_KO = {
    "running": "게임이 켜져 있어요 (꺼진 뒤 다시 시도)",
    "busy_row": "이 프로필은 이미 변경이 진행 중이에요",
    "delete_pending": "영구 밴 삭제 대기 중인 프로필이에요",
    "group_proxy": "그룹에 속한 프로필이에요. 프록시는 관리 › 그룹의 '프록시 교체'로 바꿔요",
    "not_found": "Violet에 그 프로필·프록시·설정 프로필이 없어요",
    "managed_proxy": "Violet 프록시는 받은 게임 계정의 프로필에만 달 수 있어요",
    "rate_limited": "Violet 요청 한도에 걸렸어요",
    "timeout": "Violet이 답하지 않았고, 다음 목록에도 반영되지 않았어요",
    "not_applied": "Violet은 성공이라 했지만 목록에 반영되지 않았어요",
    "name_mismatch": "그 id의 프로필 이름이 달라졌어요 (손대지 않음)",
    "name_taken": "그 이름을 다른 프로필이 쓰고 있어요",
    "invalid": "Violet이 요청을 거부했어요 (값이 맞지 않음)",
    "gone": "타워 목록에서 사라진 프로필이에요",
}


def is_masked(name) -> bool:
    return bool(MASK_RE.match(str(name or "").strip()))


def pattern_names(pattern, count: int, start=1, pad=0) -> list:
    """"A-{n}" -> A-1, A-2 ... ({n} = start + position, zero-padded to `pad` digits). Without {n} every row gets the same text
    (the uniqueness check then refuses more than one row)."""
    text = str(pattern or "").strip()
    try:
        start, pad = int(start), int(pad)
    except (TypeError, ValueError):
        start, pad = 1, 0
    start, pad = max(0, min(start, 10 ** 9)), max(0, min(pad, 9))
    return [text.replace("{n}", str(start + i).zfill(pad)) for i in range(max(0, int(count)))]


def name_problem(name):
    """None when `name` may be given to a profile, else a short code."""
    if not isinstance(name, str) or not name.strip():
        return "empty"
    if name != name.strip():
        return "space"
    if len(name) > NAME_MAX:
        return "too_long"
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        return "chars"
    if "{n}" in name:
        return "pattern"
    if is_masked(name) or "***" in name:
        return "mask"                # the dashboard reads such a name as "unnamed profile showing a masked e-mail"
    return None


NAME_KO = {"empty": "이름이 비어 있어요", "space": "이름 앞뒤에 공백이 있어요", "too_long": f"이름은 {NAME_MAX}자까지예요", "chars": "이름에 쓸 수 없는 문자가 있어요",
           "pattern": "{n}은 일괄 패턴에서만 써요", "mask": "가린 이메일처럼 보이는 이름(별표)은 못 써요",
           "dup": "선택한 프로필끼리 이름이 겹쳐요", "name_taken": "다른 프로필이 이미 쓰는 이름이에요",
           "roster_login": "등록된 계정 ID와 같은 이름은 그 계정에 잘못 연결돼서 못 써요", "roster_name": "대시보드가 다른 계정의 프로필 이름으로 쓰는 이름이에요"}


class ProfileManager:
    def __init__(self, fl) -> None:
        self.fl = fl
        self.rows = {}               # profile id -> {"st","err","msg","set","show","expect","after","tries","t","tr","ok","opid","undo"}
        self.queue = []              # profile ids waiting for their op, in order
        self.before = {}             # profile id -> {"name","unnamed","proxyId","settingsId"} before this session's first change
        self.tok, self.tok_t = float(BURST), None
        self.hold = 0                # nothing goes out before this time (Violet said rate_limited / busy)
        self.seq = 0
        self.ctl_seen = None         # last request of a controller that understands `update`
        self.old_seen = None         # ... of one that does not

    # ---------------------------------------------------------------- reading
    def _profs(self) -> list:
        return [p for p in self.fl.f["profiles"] if p.get("game") == GAME]

    def _linked(self) -> dict:
        return {e["profileId"]: login for login, e in self.fl.f["roster"].items() if e.get("profileId") is not None}

    def _group_of(self, login):
        return next((g for g in self.fl.f["groups"] if login in g["accounts"]), None) if login else None

    @staticmethod
    def _label(x):
        return f"{x['ip']}:{x['port']}" if x and x.get("ip") else None

    def _running(self, prof: dict, login, now: int) -> bool:
        if prof.get("running"):
            return True
        if not login:
            return False
        import fleet as F
        a = self.fl._acct(login)
        return self.fl._web_running(login, now) or bool(a and a.get("lastSeen") and now - a["lastSeen"] < F.ALIVE_MS)

    def _px_block(self, label, now):
        if not label:
            return None
        return "quarantine" if self.fl._quarantined(label, now) else "bad" if label in self.fl.f["proxyBad"] else None

    def seen(self, body: dict, now: int) -> bool:
        """Called for every controller request: can this controller carry out an `update` op?"""
        try:
            new = int(body.get("ctl") or 0) >= 2
        except (TypeError, ValueError):
            new = False
        if new:
            self.ctl_seen = now
        else:
            self.old_seen = now
        return new

    def view(self, now: int) -> dict:
        import fleet as F
        f = self.fl.f
        px = {x["id"]: x for x in f["proxies"]}
        sp = {s["id"]: s["name"] for s in f.get("settingsList") or []}
        linked, used = self._linked(), {}
        for p in f["profiles"]:
            if p.get("proxyId") is not None:
                used[p["proxyId"]] = used.get(p["proxyId"], 0) + 1
        rows = []
        for p in self._profs():
            x, login = px.get(p.get("proxyId")), linked.get(p["id"])
            g = self._group_of(login)
            row = {"id": p["id"], "name": p["name"], "unnamed": is_masked(p["name"]), "proxyId": p.get("proxyId"),
                   "proxy": self._label(x) or (f"#{p['proxyId']}" if p.get("proxyId") is not None else None),
                   "settingsId": p.get("settingsId"),
                   "settings": sp.get(p.get("settingsId")) or (f"#{p['settingsId']}" if p.get("settingsId") is not None else None),
                   "running": self._running(p, login, now)}
            if x and x.get("managed"):
                row["managed"] = True
            if p["id"] in f["towerPids"]:
                row["tower"] = True
            if p.get("extra"):
                row["extra"] = True
            if g:
                row["group"] = self.fl._gname(g)
            elif login:
                row["linked"] = True
            rows.append(row)
        alive = lambda t: bool(t and now - t < F.ALIVE_MS)
        job = {str(pid): {k: r[k] for k in ("st", "err", "msg", "show", "undo") if r.get(k) not in (None, "", False)} for pid, r in self.rows.items()}
        tally = {}
        for r in self.rows.values():
            tally[r["st"]] = tally.get(r["st"], 0) + 1
        roster = f["roster"]
        seen_px = {}
        for x in f["proxies"]:
            seen_px.setdefault(f"{x['ip']}:{x['port']}", []).append(x["id"])
        tp = set(f["towerPids"])
        check = {"bankNoProfile": sorted(l for l, e in roster.items() if not e.get("pidOnly") and e.get("match") == "none")[:200],
                 "bankUnsure": sorted(l for l, e in roster.items() if e.get("match") == "ambiguous")[:200],
                 "profileNoBank": sum(1 for p in f["profiles"] if p["id"] not in tp and p["id"] not in linked)
                                  + sum(1 for e in roster.values() if e.get("pidOnly")),
                 "violetPxTwice": sorted(k for k, v in seen_px.items() if len(v) > 1)[:200],
                 "poolNotInViolet": sorted(x for x in f["proxyPool"] if x not in seen_px)[:200],
                 "violetNotInPool": sorted(k for k, v in seen_px.items() if k not in f["proxyPool"]
                                           and not any(x.get("managed") for x in f["proxies"] if x["id"] in v))[:200]}
        return {"game": GAME, "rows": rows, "check": check,
                "proxies": [{"id": x["id"], "name": x.get("name") or "", "label": self._label(x), "used": used.get(x["id"], 0),
                             **({"managed": True} if x.get("managed") else {}),
                             **({"blocked": b} if (b := self._px_block(self._label(x), now)) else {})} for x in f["proxies"]],
                "settings": [{"id": s["id"], "name": s["name"]} for s in f.get("settingsList") or []],
                "tower": {"list": bool(f["profiles"]), "ctl": alive(self.ctl_seen), "old": alive(self.old_seen) and not alive(self.ctl_seen),
                          "other": sum(1 for p in f["profiles"] if p.get("game") not in (GAME, None)),
                          "noGame": sum(1 for p in f["profiles"] if p.get("game") is None),
                          "cut": bool(f.get("profilesCut")), "halt": bool(f["halt"]["on"])},
                "job": job, "tally": tally, "undo": self._undoable(), "errKo": ERR_KO}

    def _undoable(self) -> int:
        """How many profiles differ right now from what they were before this session's first change."""
        by_id = {p["id"]: p for p in self._profs()}
        return sum(1 for pid, was in self.before.items() if (p := by_id.get(pid)) and (
            p["name"] != was["name"] or int(p.get("proxyId") or 0) != int(was["proxyId"] or 0) or int(p.get("settingsId") or 0) != int(was["settingsId"] or 0)))

    # ---------------------------------------------------------------- planning
    def _name_sets(self):
        """(lower name -> profile id over ALL profiles, lower login -> login, lower dashboard profile name -> login)."""
        f = self.fl.f
        taken = {}
        for p in f["profiles"]:
            taken.setdefault(str(p["name"]).lower(), p["id"])
        logins = {login.lower(): login for login in f["roster"]}
        names = {}
        for login, e in f["roster"].items():
            for k in ("profName", "provName", "webName"):
                if e.get(k):
                    names.setdefault(str(e[k]).lower(), login)
        return taken, logins, names

    def _name_clash(self, pid: int, name: str, own, sets):
        taken, logins, names = sets
        low = name.lower()
        if taken.get(low) not in (None, pid):
            return "name_taken"
        m = GROUP_PREFIX_RE.match(name)
        for cand in {low, m.group(1).lower() if m else low}:
            if cand in logins and logins[cand] != own:
                return "roster_login"
        if low in names and names[low] != own:
            return "roster_name"
        return None

    def _vet(self, prof: dict, want: dict, now: int, linked: dict):
        """Per-row rules. Returns (set, skip, warn): `set` = the fields that would really change, `skip` = why the row is left
        alone (None = it goes out), `warn` = notes for the admin."""
        login = linked.get(prof["id"])
        warn, todo = [], {}
        if "name" in want and want["name"] != prof["name"] and not (want["name"] == "" and is_masked(prof["name"])):
            todo["name"] = want["name"]
        if "proxyId" in want and int(want["proxyId"]) != int(prof.get("proxyId") or 0):
            todo["proxyId"] = int(want["proxyId"])
        if "settingsId" in want and int(want["settingsId"]) != int(prof.get("settingsId") or 0):
            todo["settingsId"] = int(want["settingsId"])
        if want.get("cred"):
            todo["cred"] = want["cred"]                  # V1 cards (fleet._v1_cards): this CAR's e-mail + password go on the card (never readable back)
        if "proxyId" in todo:
            g = self._group_of(login)
            x = next((x for x in self.fl.f["proxies"] if x["id"] == todo["proxyId"]), None)
            if g and (self._label(x) or "") != (g.get("proxy") or ""):
                warn.append("group_proxy")               # the group decides its members' proxy (ban chain, quarantine, refill)
                if len(todo) == 1:
                    return todo, "group_proxy", warn
                del todo["proxyId"]
        if not todo:
            return {}, None, warn
        row = self.rows.get(prof["id"])
        if row and row["st"] in ACTIVE:
            return todo, "busy_row", warn
        if login and login in self.fl.f["delQ"]:
            return todo, "delete_pending", warn
        if self._running(prof, login, now):
            return todo, "running", warn
        if "name" in todo and login:
            warn.append("relink")                        # the dashboard follows the rename (roster link, the card the agent presses)
        return todo, None, warn

    def _show(self, todo: dict) -> dict:
        f = self.fl.f
        out = {}
        if "name" in todo:
            out["name"] = todo["name"] if todo["name"] != "" else "(이름 지움)"
        if "proxyId" in todo:
            x = next((x for x in f["proxies"] if x["id"] == todo["proxyId"]), None)
            out["proxy"] = "없음" if not todo["proxyId"] else (self._label(x) or f"#{todo['proxyId']}")
        if "settingsId" in todo:
            s = next((s for s in f.get("settingsList") or [] if s["id"] == todo["settingsId"]), None)
            out["settings"] = "지정 안 함" if not todo["settingsId"] else (s["name"] if s else f"#{todo['settingsId']}")
        return out

    def plan(self, body: dict, now: int) -> dict:
        """What `apply` would do, without doing it. body: {"ids": [profile id], "name": {"pattern","start","pad"} | {"each": {id: name}},
        "proxy": {"mode": "one", "id"} | {"mode": "none"} | {"mode": "share", "ids": [proxy id], "per": 3}, "settings": {"id": id | 0}}.
        Rows come in the tower's list order. Any entry in "errors" blocks the whole apply."""
        f = self.fl.f
        errors, rows = [], []

        def bad(code, text, pid=None):
            errors.append({"code": code, "text": text, **({"id": pid} if pid is not None else {})})

        raw = body.get("ids") if isinstance(body.get("ids"), list) else []
        ids = {int(x) for x in raw[:MAX_BATCH * 4] if isinstance(x, (int, float)) and not isinstance(x, bool)}
        profs = [p for p in self._profs() if p["id"] in ids]
        if not profs:
            bad("none", "선택한 프로필이 없어요 (타워 목록에 있는 Classic 프로필만 바꿀 수 있어요)")
        if len(profs) > MAX_BATCH:
            bad("too_many", f"한 번에 {MAX_BATCH}개까지예요")
            profs = profs[:MAX_BATCH]
        gone = len(ids) - len({p["id"] for p in profs})
        linked, sets = self._linked(), self._name_sets()
        nspec, pspec, sspec = body.get("name"), body.get("proxy"), body.get("settings")
        if not any(isinstance(s, dict) for s in (nspec, pspec, sspec)):
            bad("nothing", "바꿀 내용을 고르지 않았어요")
        # ---- names
        names = {}
        if isinstance(nspec, dict):
            group_names = isinstance(nspec.get("each"), dict) and all(isinstance(v, str) and GROUP_NAME_RE.match(v) for v in nspec["each"].values())
            if f.get("profilesCut") and not group_names:     # group names ("3-7-B") only come from the dashboard: those may go on a cut list
                bad("cut", "Violet이 프로필 목록을 잘라 보내서(512개 초과) 이름이 겹치는지 확인할 수 없어요. 그룹 이름(예: 1-1-A) 말고는 이름 바꾸기가 막혀 있어요")
            if isinstance(nspec.get("each"), dict):
                for p in profs:
                    v = nspec["each"].get(str(p["id"]))
                    if v is not None:
                        names[p["id"]] = v if isinstance(v, str) else ""
            else:
                if len(profs) > 1 and "{n}" not in str(nspec.get("pattern") or ""):
                    bad("pattern", "여러 개를 한 번에 바꿀 때는 패턴에 {n}이 있어야 해요 (예: A-{n})")
                for p, v in zip(profs, pattern_names(nspec.get("pattern"), len(profs), nspec.get("start", 1), nspec.get("pad", 0))):
                    names[p["id"]] = v
            seen = {}
            for p in profs:
                v = names.get(p["id"])
                if v is None or v == p["name"]:
                    continue
                code = name_problem(v) or self._name_clash(p["id"], v, linked.get(p["id"]), sets)
                if not code and v.lower() in seen:
                    code = "dup"
                seen.setdefault(str(v).lower(), p["id"])
                if code:
                    bad(code, NAME_KO.get(code, code), p["id"])
        # ---- proxy
        px = {x["id"]: x for x in f["proxies"]}
        proxy_of = {}

        def px_ok(pid_):
            x = px.get(pid_)
            if x is None:
                bad("not_found", f"타워가 보고한 프록시 목록에 없는 프록시예요 (#{pid_})")
            elif x.get("managed"):
                bad("managed_proxy", f"{self._label(x)}: Violet 프록시예요. 받은 게임 계정의 프로필에만 달 수 있어서 여기서는 못 골라요")
            elif (b := self._px_block(self._label(x), now)):
                bad("proxy_blocked", f"{self._label(x)}: " + ("밴으로 7일 격리 중인" if b == "quarantine" else "밴/오류로 표시된") + " 프록시예요")
            else:
                return True
            return False

        if isinstance(pspec, dict):
            mode = pspec.get("mode")
            if mode == "none":
                proxy_of = {p["id"]: 0 for p in profs}
            elif mode == "one":
                one = pspec.get("id")
                if not isinstance(one, (int, float)) or isinstance(one, bool):
                    bad("proxy", "프록시를 골라요")
                elif px_ok(int(one)):
                    proxy_of = {p["id"]: int(one) for p in profs}
            elif mode == "share":
                try:
                    per = int(pspec.get("per") or 3)
                except (TypeError, ValueError):
                    per = 3
                per = max(1, min(per, SHARE_MAX))
                pick = [int(x) for x in (pspec.get("ids") if isinstance(pspec.get("ids"), list) else []) if isinstance(x, (int, float)) and not isinstance(x, bool)]
                pick = list(dict.fromkeys(pick))
                need = -(-len(profs) // per)
                if not pick:
                    bad("proxy", "나눠 쓸 프록시를 골라요")
                elif all([px_ok(x) for x in pick]):
                    if len(pick) < need:
                        bad("proxy_short", f"프록시가 모자라요: 프로필 {len(profs)}개를 {per}개씩 나누려면 {need}개가 필요한데 {len(pick)}개를 골랐어요")
                    else:
                        proxy_of = {p["id"]: pick[i // per] for i, p in enumerate(profs)}
            else:
                bad("proxy", "프록시 방식을 골라요")
        # ---- settings profile
        sset = None
        if isinstance(sspec, dict):
            sid = sspec.get("id")
            if not isinstance(sid, (int, float)) or isinstance(sid, bool):
                bad("settings", "설정 프로필을 골라요")
            elif int(sid) and not any(s["id"] == int(sid) for s in f.get("settingsList") or []):
                bad("not_found", f"타워가 보고한 설정 프로필 목록에 없어요 (#{int(sid)})")
            else:
                sset = int(sid)
        # ---- rows
        counts = {"change": 0, "skip": 0, "same": 0}
        after_px = {p["id"]: p.get("proxyId") for p in f["profiles"]}
        for p in profs:
            want = {}
            if p["id"] in names:
                want["name"] = names[p["id"]]
            if p["id"] in proxy_of:
                want["proxyId"] = proxy_of[p["id"]]
            if sset is not None:
                want["settingsId"] = sset
            todo, skip, warn = self._vet(p, want, now, linked)
            row = {"id": p["id"], "name": p["name"], "set": todo, "show": self._show(todo)}
            if skip:
                row["skip"] = skip
            if warn:
                row["warn"] = warn
            counts["skip" if skip else "change" if todo else "same"] += 1
            if "proxyId" in todo and not skip:
                after_px[p["id"]] = todo["proxyId"] or None
            rows.append(row)
        load = {}
        for v in after_px.values():
            if v:
                load[v] = load.get(v, 0) + 1
        touched = {r["set"]["proxyId"] for r in rows if "proxyId" in r["set"] and r["set"]["proxyId"]}
        heavy = [{"proxy": self._label(px.get(i)) or f"#{i}", "n": load[i]} for i in sorted(touched) if load.get(i, 0) > 3]
        return {"rows": rows, "errors": errors, "counts": counts, "gone": gone, "heavy": heavy}

    # ---------------------------------------------------------------- dashboard actions
    def action(self, body: dict) -> dict:
        now, act = self.fl._now(), body.get("action")
        if act == "preview":
            return {"ok": True, **self.plan(body, now)}
        if act == "apply":
            return self.apply(body, now)
        if act in ("retry", "undo") and not self._profs():
            return {"error": "no_list"}                  # without the tower's list nothing can be compared: keep everything as it is
        if act == "retry":
            return self.retry(body, now)
        if act == "undo":
            return self.undo(now)
        if act == "clear":
            n = len(self.rows)
            self.rows = {pid: r for pid, r in self.rows.items() if r["st"] in ACTIVE}
            return {"ok": True, "cleared": n - len(self.rows)}
        if act == "cancel":                              # what has not gone out yet
            n = 0
            for pid in self.queue:
                if self.rows.get(pid, {}).get("st") == "queued":
                    del self.rows[pid]
                    n += 1
            self.queue = []
            return {"ok": True, "cancelled": n}
        return {"error": "unknown action"}

    def _enqueue(self, prof: dict, todo: dict, skip, undo: bool = False) -> None:
        pid = prof["id"]
        row = {"st": "skipped" if skip else "queued", "err": skip, "msg": "", "set": dict(todo), "show": self._show(todo),
               "expect": prof["name"], "tries": 0, "t": None, "tr": None, "ok": None, "opid": None, "undo": undo}
        if undo and todo.get("name") == "":
            row["after"] = (self.before.get(pid) or {}).get("name")      # an unnamed profile shows its masked e-mail again
        self.rows[pid] = row
        if not skip:
            self.queue.append(pid)

    def apply(self, body: dict, now: int, quiet: bool = False) -> dict:
        plan = self.plan(body, now)
        if plan["errors"]:
            return {"error": "invalid", **plan}
        by_id = {p["id"]: p for p in self._profs()}
        kinds = {"name": 0, "proxyId": 0, "settingsId": 0}
        for r in plan["rows"]:
            if not r["set"] or r.get("skip") == "busy_row":
                continue
            prof = by_id[r["id"]]
            if not r.get("skip"):
                self.before.setdefault(prof["id"], {"name": prof["name"], "unnamed": is_masked(prof["name"]),
                                                    "proxyId": prof.get("proxyId"), "settingsId": prof.get("settingsId")})
                for k in r["set"]:
                    kinds[k] += 1
            self._enqueue(prof, r["set"], r.get("skip"))
        c = plan["counts"]
        if not quiet:
            self.fl._audit(f"기존 프로필 변경 요청: {c['change']}개 (이름 {kinds['name']} · 프록시 {kinds['proxyId']} · 설정 프로필 {kinds['settingsId']})"
                           + (f", 건너뜀 {c['skip']}개" if c["skip"] else ""))
        return {"ok": True, "queued": c["change"], "skipped": c["skip"], "same": c["same"], **plan}

    def retry(self, body: dict, now: int) -> dict:
        """Skipped / failed rows go out again, checked against the list as it is NOW (what is already in place is not sent)."""
        want = {int(x) for x in body.get("ids")} if isinstance(body.get("ids"), list) else None
        by_id, linked, sets = {p["id"]: p for p in self._profs()}, self._linked(), self._name_sets()
        again = still = 0
        for pid, row in list(self.rows.items()):
            if row["st"] not in ("skipped", "failed") or (want is not None and pid not in want):
                continue
            prof = by_id.get(pid)
            if prof is None:
                row.update(st="failed", err="gone")
                continue
            del self.rows[pid]                           # (so _vet does not see the row itself as "in progress")
            todo, skip, _ = self._vet(prof, row["set"], now, linked)
            if "name" in todo and todo["name"] != "" and (code := self._name_clash(pid, todo["name"], linked.get(pid), sets)):
                self.rows[pid] = {**row, "st": "failed", "err": "name_taken" if code == "name_taken" else code}
                continue
            if not todo and not skip:
                self.rows[pid] = {**row, "st": "done", "err": None, "msg": ""}
                continue
            if not skip and not row.get("undo"):
                self.before.setdefault(pid, {"name": prof["name"], "unnamed": is_masked(prof["name"]),
                                             "proxyId": prof.get("proxyId"), "settingsId": prof.get("settingsId")})
            self._enqueue(prof, todo or row["set"], skip, undo=bool(row.get("undo")))
            if row.get("after") is not None:
                self.rows[pid]["after"] = row["after"]
            again, still = again + (0 if skip else 1), still + (1 if skip else 0)
        return {"ok": True, "queued": again, "skipped": still}

    def undo(self, now: int) -> dict:
        """Queue the reverse updates: every profile changed in this session goes back to what it was before its first change."""
        by_id, linked, sets = {p["id"]: p for p in self._profs()}, self._linked(), self._name_sets()
        queued = skipped = failed = 0
        for pid, was in list(self.before.items()):
            row = self.rows.get(pid)
            if row and row["st"] in ACTIVE:
                continue                                 # still on its way: undo it once it has settled
            prof = by_id.get(pid)
            del self.before[pid]
            if prof is None:
                continue
            want = {"name": "" if was["unnamed"] else was["name"], "proxyId": int(was["proxyId"] or 0), "settingsId": int(was["settingsId"] or 0)}
            self.rows.pop(pid, None)
            self.before[pid] = was                       # (_enqueue reads the old masked name from here)
            todo, skip, _ = self._vet(prof, want, now, linked)
            if "name" in todo and todo["name"] != "" and self._name_clash(pid, todo["name"], linked.get(pid), sets):
                self.rows[pid] = {"st": "failed", "err": "name_taken", "msg": "", "set": todo, "show": self._show(todo), "expect": prof["name"],
                                  "tries": 0, "t": None, "tr": None, "ok": None, "opid": None, "undo": True}
                failed += 1
            elif todo:
                self._enqueue(prof, todo, skip, undo=True)
                queued, skipped = queued + (0 if skip else 1), skipped + (1 if skip else 0)
            del self.before[pid]
        if queued or skipped or failed:
            self.fl._audit(f"기존 프로필 되돌리기 요청: {queued}개" + (f", 건너뜀 {skipped}개" if skipped else "") + (f", 실패 {failed}개" if failed else ""))
        return {"ok": True, "queued": queued, "skipped": skipped, "failed": failed}

    # ---------------------------------------------------------------- ops (controller side)
    def _take(self, now: int) -> bool:
        if self.tok_t is None:
            self.tok_t = now
        if now > self.tok_t:
            self.tok = min(float(BURST), self.tok + (now - self.tok_t) / OP_GAP_MS)
        self.tok_t = max(self.tok_t, now)
        if self.tok < 1 or now < self.hold:
            return False
        self.tok -= 1
        return True

    def _expire(self, now: int) -> None:
        for row in self.rows.values():
            if row["st"] == "sent" and now - row["t"] > OP_WAIT_MS:
                row.update(st="verify", ok=False, err="timeout", tr=now)     # never sent again by itself: the next list decides

    def ops(self, now: int, room: int = BURST, trusted: bool = True) -> list:
        """`update` ops for one controller answer: at most BURST at once, then one per OP_GAP_MS, never for a running profile."""
        self._expire(now)
        out = []
        if not self.queue or not self._profs():          # no usable list right now (e.g. the last one came from an old controller): wait
            return out
        by_id, linked, sets = {p["id"]: p for p in self._profs()}, self._linked(), self._name_sets()
        while self.queue and len(out) < min(room, BURST):
            pid = self.queue[0]
            row = self.rows.get(pid)
            if not row or row["st"] != "queued":
                self.queue.pop(0)
                continue
            prof = by_id.get(pid)
            if prof is None:
                self.queue.pop(0)
                row.update(st="failed", err="gone")
                continue
            if self._running(prof, linked.get(pid), now):
                self.queue.pop(0)
                row.update(st="skipped", err="running")
                continue
            del self.rows[pid]
            todo, skip, _ = self._vet(prof, row["set"], now, linked)
            self.rows[pid] = row
            if skip or not todo:
                self.queue.pop(0)
                row.update(st="skipped" if skip else "done", err=skip)
                if not skip:
                    self._done(pid, row, prof)
                continue
            if todo.get("name") and self._name_clash(pid, todo["name"], linked.get(pid), sets):
                self.queue.pop(0)
                row.update(st="failed", err="name_taken")        # somebody took the name since the preview
                continue
            cred = None
            if todo.get("cred"):
                cred = self.fl.sec.account_credentials(todo["cred"]) if (trusted and self.fl.sec) else None
                if not cred or not cred.get("pw"):
                    break                                # a password only goes to a trusted controller: wait for one
            if sum(1 for r in self.rows.values() if r["st"] == "sent") >= MAX_OUT or not self._take(now):
                break
            self.queue.pop(0)
            self.seq += 1
            row.update(st="sent", t=now, opid=self.seq, expect=prof["name"], set=todo)
            op = {"op": "update", "id": self.seq, "profile": pid, "expect": prof["name"]}
            if "name" in todo:
                op["name"] = todo["name"]
                if row.get("after"):
                    op["after"] = row["after"]
            if "proxyId" in todo:
                op["proxyId"] = todo["proxyId"]
            if "settingsId" in todo:
                op["settingsId"] = todo["settingsId"]
            if cred:
                op["email"], op["password"] = todo["cred"], cred["pw"]
            out.append(op)
        return out

    def result(self, pc: int, body: dict, now: int) -> None:
        pid = body.get("profile")
        row = self.rows.get(int(pid)) if isinstance(pid, (int, float)) else None
        if not row or row["st"] != "sent" or row["opid"] != body.get("id"):
            return                                       # an answer to something we no longer wait for
        err, text = str(body.get("error") or "?")[:40], str(body.get("message") or "")[:200]
        if body.get("ok"):
            row.update(st="verify", ok=True, err=None, tr=now)
        elif err in RETRY_LATER:
            row["tries"] += 1
            self.hold = now + BUSY_HOLD_MS
            self.tok = 0.0
            if row["tries"] < MAX_TRY:
                row.update(st="queued", opid=None)
                self.queue.append(int(pid))
            else:
                row.update(st="failed", err=err, msg=text)
        elif err == "running":
            row.update(st="skipped", err="running")
        elif err in ("timeout", "controller_timeout"):
            row.update(st="verify", ok=False, err="timeout", tr=now, msg=text)   # may still have gone through: the next list decides
        else:
            row.update(st="failed", err=err, msg=text)
            self.fl.farm._log("warn", f"PC{pc} profile update {int(pid)} failed: {err}" + (f" | {text}" if text else ""))
        self.fl.touch()

    def _matches(self, row: dict, prof: dict) -> bool:
        todo = row["set"]
        if "name" in todo:
            if todo["name"] == "":
                if not (is_masked(prof["name"]) and (not row.get("after") or prof["name"].lower() == str(row["after"]).lower())):
                    return False
            elif prof["name"] != todo["name"]:
                return False
        if "proxyId" in todo and int(prof.get("proxyId") or 0) != todo["proxyId"]:
            return False
        if "settingsId" in todo and int(prof.get("settingsId") or 0) != todo["settingsId"]:
            return False
        return True

    def on_list(self, now: int) -> None:
        """A fresh profile list arrived: compare it with what was asked."""
        self._expire(now)
        by_id = {p["id"]: p for p in self.fl.f["profiles"]}
        changed = False
        for pid, row in self.rows.items():
            if row["st"] != "verify":
                continue
            prof = by_id.get(pid)
            if prof is None:
                row.update(st="failed", err="gone")
            elif self._matches(row, prof):
                row.update(st="done", err=None, msg="")
                self._done(pid, row, prof)
            elif now - row["tr"] >= SETTLE_MS:
                row.update(st="failed", err="not_applied" if row["ok"] else "timeout")
            else:
                continue
            changed = True
        if changed:
            self.fl.touch()

    def _done(self, pid: int, row: dict, prof: dict) -> None:
        """Keep the dashboard's own records in step with the change (the link to the roster is the profile id, which stays)."""
        f = self.fl.f
        login = next((l for l, e in f["roster"].items() if e.get("profileId") == pid), None)
        if not login:
            return
        ent, todo = f["roster"][login], row["set"]
        if "name" in todo:
            if todo["name"] != "":
                ent["profName"] = prof["name"]           # what the browser agent looks for on the site / presses Launch on
                if ent.get("provName"):
                    ent["provName"] = prof["name"]
            else:
                ent.pop("profName", None)
            ent.pop("webName", None)
        if "proxyId" in todo and not self._group_of(login):
            x = next((x for x in f["proxies"] if x["id"] == todo["proxyId"]), None)
            label = self._label(x) or ""
            ent["proxy"] = label if label in f["proxyPool"] else ""
        self.fl._save()
