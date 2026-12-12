"""런 시뮬레이션: 실제 허브 코드(farm.py, fleet.py, v1sync.py, mirror.py)와 실제 V1 서버(H1 server.js)를 빠른 가짜 시계로 돌려요.

    python sim/run_sim.py [--days 12] [--entries 2] [--spares 1] [--seed 7] [--fault-day 9] [--h1 ../h1] [--out sim/out]

흐름 (실제 운영과 같아요):
    V1 /api/all?hub=1  -> v1sync.translate / fleet.sync_from_v1 / fleet.set_v1plan   (허브가 V1 스케줄을 받음)
    그 스케줄의 차례대로 가짜 RACER가 켜지고 hello / report  -> fleet.hello / fleet.report (허브의 실제 판단)
    report마다 mirror.row_for + rename -> V1 /api/feed  (허브가 이름을 바꿔 V1에 보냄)
    V1의 CAR 기량 · 성격 · 단계 · 점수 · REPAIR를 다시 읽어서 허브 상태와 맞는지 확인

가짜인 것: 게임 쪽 (레벨이 오르는 속도, 메소, 캐릭터 생성 응답)과 시계. 허브와 V1 코드는 그대로예요.
결과: out/sim.json (타임라인) + out/sim.html (재생 화면), 이상한 점은 콘솔과 화면의 "점검" 칸에.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import types
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import farm as farm_mod  # noqa: E402
import fleet as fleet_mod  # noqa: E402
import mirror as mirror_mod  # noqa: E402
from farm import FarmStore  # noqa: E402
from fleet import Fleet  # noqa: E402
from mirror import Mirror, row_for, where_of  # noqa: E402
from secrets_store import SecretStore  # noqa: E402
from v1sync import V1Sync  # noqa: E402

H, MIN, DAY = 3_600_000, 60_000, 86_400_000
JOBS = set(farm_mod.CLASSES)
STATE_TO_STAGE = None            # naming.json states (허브 단계 -> V1 단계 이름), 아래에서 읽음


class Clock:
    def __init__(self, t: int, file: str) -> None:
        self.t, self.file = t, file
        self.write()

    def __call__(self) -> int:
        return self.t

    def write(self) -> None:
        with open(self.file, "w") as f:
            f.write(str(self.t))

    def step(self, ms: int) -> None:
        self.t += ms
        self.write()


class V1:
    def __init__(self, base: str, admin: str, hub: str) -> None:
        self.base, self.admin, self.hub = base, admin, hub

    def call(self, method: str, path: str, body=None, token=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + (token or self.admin)})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode() or "null")


class Game:
    """가짜 RACER 한 대 (게임 쪽만 가짜): 허브가 준 cmd대로 움직여요."""

    def __init__(self, login: str, pid: int, rng: random.Random) -> None:
        self.login, self.pid, self.rng = login, pid, rng
        self.on = False
        self.seat = None
        self.chars: dict[str, float] = {}     # 캐릭터 이름 -> 레벨 (소수: 시간에 따라 조금씩)
        self.char = None
        self.meso = 0
        self.speed = rng.uniform(0.75, 1.3)   # 이 RACER의 손 빠르기
        self.cmd: dict | None = None
        self.quests = {}

    def level(self) -> int | None:
        return int(self.chars[self.char]) if self.char in self.chars else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=12)
    ap.add_argument("--entries", type=int, default=2)
    ap.add_argument("--spares", type=int, default=1)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--step", type=int, default=10, help="한 번에 지나가는 분")
    ap.add_argument("--fault-day", type=float, default=9.5, help="이 날 첫 ENTRY의 A CAR에 고장 신호 (0 = 안 함)")
    ap.add_argument("--no-sim-tab", action="store_true", help="SIMULATION 탭 시험(단계 바꾸기, 꺼짐 신호 끄기)을 안 함")
    ap.add_argument("--missions", default="", help="임무 번호 (쉼표로): naming.json 임무 칸을 채운 걸로 시험")
    ap.add_argument("--h1", default=os.environ.get("H1_DIR") or os.path.join(os.path.dirname(ROOT), "h1"))
    ap.add_argument("--out", default=os.path.join(ROOT, "sim", "out"))
    ap.add_argument("--port", type=int, default=3977)
    args = ap.parse_args()
    rng = random.Random(args.seed)

    tmp = tempfile.mkdtemp(prefix="sim-")
    clock = Clock(1_797_120_000_000, os.path.join(tmp, "clock"))      # 2026-12-14 00:00 UTC (월)
    clock.t -= clock.t % DAY
    clock.write()

    # 허브 쪽 시계: farm / fleet / mirror가 쓰는 time.time()도 가짜 시계로
    fake_time = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("_")})
    fake_time.time = lambda: clock() / 1000
    mirror_mod.time = fake_time

    # V1 서버 (실제 H1 server.js), 시계만 가짜
    admin, hubtok = "sim-admin", "sim-hub"
    env = dict(os.environ, DATA_DIR=os.path.join(tmp, "v1"), API_TOKEN=admin, HUB_TOKEN=hubtok, PORT=str(args.port),
               SIM_CLOCK_FILE=clock.file)
    node = subprocess.Popen(["node", "-r", os.path.join(ROOT, "sim", "fakeclock.js"), "server.js"], cwd=args.h1, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{args.port}"
    v1 = V1(base, admin, hubtok)
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/health", timeout=1)
            break
        except Exception:      # noqa: BLE001
            time.sleep(0.1)
    try:
        return run(args, rng, clock, v1, tmp)
    finally:
        node.terminate()
        shutil.rmtree(tmp, ignore_errors=True)


def run(args, rng, clock, v1: V1, tmp: str) -> int:
    naming = json.load(open(os.path.join(ROOT, "naming.json"), encoding="utf-8"))
    states = naming.get("states") or {}
    if args.missions:
        naming.setdefault("missions", {})["ids"] = [x.strip() for x in args.missions.split(",")]
    # ---- V1 준비: LEAGUE 1, ENTRY n개 (CAR 3대 + SPARE CAR 1대 + COMPONENTS 1개)
    n_e = args.entries
    cars = [f"r{i + 1:02d}" for i in range(3 * n_e + args.spares)]
    v1.call("POST", "/api/leagues/upsert", {"rows": [{"no": 1, "brand": "SIM"}]})
    v1.call("POST", "/api/components/upsert", {"rows": [{"line": f"10.9.0.{k + 1}:80:u{k}:p{k}"} for k in range(n_e)]})
    v1.call("POST", "/api/cars/upsert", {"rows": [{"name": c, "secret": "pw", "preferred_start": rng.choice([0, 6, 8, 14, 16, 22]),
                                                   "spare": i >= 3 * n_e} for i, c in enumerate(cars)]})
    spares = cars[3 * n_e:]                     # ENTRY마다 전용 SPARE CAR 1대 (형, 2026-12-09). 모자라면 그 ENTRY는 SPARE 없음
    v1.call("POST", "/api/entries/upsert", {"rows": [{"name": f"E{k + 1}", "league": "1", "cars": cars[3 * k:3 * k + 3],
                                                      "spare": spares[k] if k < len(spares) else None,
                                                      "component": f"10.9.0.{k + 1}:80:u{k}:p{k}"} for k in range(n_e)]})

    # ---- 허브: 실제 FarmStore / Fleet / V1Sync / Mirror
    farm = FarmStore(None, clock=clock)
    fl = Fleet(farm, SecretStore(os.path.join(tmp, "s.enc"), "tok"))
    fl.set_pc({"pc": 1, "sessions": n_e})
    sync = V1Sync(v1.base, v1.hub, fl, farm._lock, 999, get=lambda url: v1.call("GET", url.replace(v1.base, ""), token=v1.hub))
    sent: list = []
    mirror = Mirror(None, v1.hub, post=lambda url, body: (sent.append(body), v1.call("POST", "/api/feed", body, token=v1.hub))[1],
                    get=lambda path: naming)
    mirror.url = v1.base                    # 스레드 없이: flush는 시뮬레이션이 부름
    mirror.on_missions = lambda ids: farm.update_settings({"runQuests": ids})   # server.py와 같이
    mirror.refresh_naming(force=True)
    fl.on_ban = mirror.note_faults
    out0 = sync.run_once()
    if "error" in out0:
        print("V1 읽기 실패:", out0)
        return 1

    games = {c: Game(c, 500 + i, rng) for i, c in enumerate(cars)}
    profiles = [{"id": g.pid, "name": g.login, "running": False, "game": "classic"} for g in games.values()]
    with farm._lock:
        pass
    fl.hello({"pc": 1, "role": "tower", "current": None, "profiles": profiles, "proxies": [], "stage": "FIELD",
              "settingsProfiles": [p for c in farm_mod.CLASSES for p in (c, "생성-" + c)]})
    by_pid = {str(g.pid): g for g in games.values()}

    def note(body: dict, hello: bool) -> None:          # server.py mirror_note 그대로
        aid = body.get("account") if body.get("account") is not None else body.get("current")
        with farm._lock:
            login = fl._pc_login(str(aid)) if aid is not None else None
            row = row_for(farm.s, aid, body, login, 1)
            if row and row["role"] == "worker":
                row.update(where_of(fl, login))
        mirror.note(row)

    timeline, checks, events = [], [], []
    seen_check: dict = {}

    streak: dict = {}
    hit_now: set = set()

    def check(kind: str, car: str | None, text: str, hold: int = 1) -> None:
        """hold: 이 횟수(틱)만큼 이어져야 점검에 올림 (한 순간 엇갈림은 빼고)."""
        key = (kind, car, text)
        hit_now.add(key)
        streak[key] = streak.get(key, 0) + 1
        if streak[key] < hold:
            return
        if key in seen_check:
            seen_check[key]["n"] += 1
            seen_check[key]["last"] = clock()
            return
        rec = {"t": clock(), "last": clock(), "kind": kind, "car": car, "text": text, "n": 1}
        seen_check[key] = rec
        checks.append(rec)

    def event(car, text, kind="info"):
        events.append({"t": clock(), "car": car, "text": text, "kind": kind})

    end = clock() + int(args.days * DAY)
    # V1 SIMULATION 탭에서 운영자가 하는 일 (실제 V1 API로): (날, 할 일, CAR, 값)
    plan = [] if args.no_sim_tab else [
        (2.3, "force", cars[4], "READY"),            # 아직 NEWBIE일 수 있는 RACER를 READY로
        (6.2, "free", cars[-1], 180),                # SPARE를 꺼짐 신호 없이 3시간 손으로 켜기
        (2.6, "force", cars[5], "CHALLENGE WEEK"),     # 72시간을 기다리는 RACER를 바로 CHALLENGE WEEK로
        (10.6, "force", cars[3], "NEWBIE"),          # FINAL DAY까지 간 RACER에게 새 슬롯
        (11.2, "force", cars[1], "FINAL DAY"),
    ]
    plan = [(clock() + int(d * DAY), a, c, v) for d, a, c, v in plan if d < args.days]
    expect: dict = {}                                 # CAR -> (허브가 가야 할 단계, 언제까지)
    HUB_OF = {"NEWBIE": "NEW", "READY": "WAIT", "CHALLENGE WEEK": "ON", "FINAL DAY": "COMPLETE"}
    fault_at = clock() + int(args.fault_day * DAY) if args.fault_day else None
    last_sync = -1
    manual: dict = {}
    newslot: dict = {}                                # NEWBIE (새 슬롯)을 받은 CAR -> 그때까지 있던 기량 이름들 (다시 키우면 안 됨)
    prev_state, prev_stage, prev_trait = {}, {}, {}
    step = args.step * MIN
    while clock() < end:
        now = clock()
        # 0) SIMULATION 탭 (운영자)
        for item in [p for p in plan if p[0] <= now]:
            plan.remove(item)
            _, act, car, val = item
            if act == "force":
                v1.call("POST", "/api/cars/force", {"names": [car], "to": val})
                event(car, f"SIMULATION: 단계를 {val}(으)로", "sim")
                if val in HUB_OF:
                    expect[car] = (HUB_OF[val], now + 3 * step)
                if val == "NEWBIE" and games.get(car):
                    newslot[car] = set(games[car].chars)
            else:
                got = v1.call("POST", "/api/cars/free", {"names": [car], "minutes": val}) or {}
                if car in (got.get("refused") or []):         # REPAIR 중인 CAR: V1이 거절 (고장은 손으로도 안 켬)
                    event(car, f"SIMULATION: 꺼짐 신호 끄기 거절 ({got.get('why')})", "sim")
                    continue
                event(car, f"SIMULATION: 꺼짐 신호 끄기 {val}분, 손으로 켬", "sim")
                manual[car] = now + val * MIN
        for k in [k for k in streak if k not in hit_now]:
            del streak[k]
        hit_now.clear()
        if True:                                 # 실제 허브는 1초마다 V1을 읽어요: 여기서는 매 틱
            r = sync.run_once()
            if "error" in r:
                check("v1sync", None, "허브가 V1을 못 읽음: " + r["error"])
            last_sync = now
        # 1) 스케줄 차례인 RACER 켜기 (실제로는 에이전트가 켬)
        with farm._lock:
            want = {}
            for slot in fl.f["slots"].values():
                login = fl._plan_turn(slot, now)
                if login:
                    want[login] = slot
            for blk in fl.v1plan["blocks"] if fl.v1plan else []:
                if blk["spare"] and blk["start"] <= now < blk["end"] and blk["car"] in games:
                    want.setdefault(blk["car"], fl._plan_slot(blk["car"], now))
        for login, until in list(manual.items()):     # 꺼짐 신호를 끈 CAR는 손으로 켬
            if until > now:
                want.setdefault(login, None)
            else:
                del manual[login]
        for login, slot in want.items():
            g = games.get(login)
            if g and not g.on:
                g.on = True
                g.cmd = fl.hello({"pc": 1, "current": g.pid, "stage": "LOGIN", "profiles": profiles})["cmd"]
                note({"current": g.pid, "stage": "LOGIN"}, True)
                event(login, "출발 (스케줄 차례)")
        # 2) 켜진 RACER: cmd대로 움직이고 보고
        for g in games.values():
            if not g.on:
                continue
            cmd = g.cmd or {}
            act = cmd.get("action")
            body = {"pc": 1, "account": g.pid, "event": "heartbeat", "stage": "FIELD", "meso": g.meso}
            if act == "level":
                if g.login in newslot:
                    if cmd.get("needCreate"):
                        del newslot[g.login]                  # 새 슬롯: 새 기량을 만들어요 (맞음)
                    elif cmd.get("charName") in newslot[g.login]:
                        check("newslot", g.login, f"NEWBIE 새 슬롯인데 옛 기량 {cmd.get('charName')}을(를) 다시 키워요")
                if cmd.get("needCreate"):
                    name = cmd.get("newName") or f"{g.login}c{len(g.chars) + 1}"
                    g.chars[name], g.char = 1.0, name
                    r = fl.report({"pc": 1, "account": g.pid, "event": "char_created", "charName": name, "class": cmd.get("class"), "stage": "FIELD"})
                    note({"account": g.pid, "stage": "FIELD"}, False)
                    event(g.login, "새 기량 시작 (새 캐릭터)", "new")
                    g.cmd = r["cmd"]
                    continue
                if cmd.get("charName") and cmd["charName"] in g.chars:
                    g.char = cmd["charName"]
                lv = g.chars.get(g.char, 1.0)
                g.chars[g.char] = lv + g.speed * (args.step / 60) * max(0.6, 4.5 / (1 + lv / 6)) * rng.uniform(0.6, 1.4)
                g.meso += int(rng.uniform(800, 4000) * args.step * (1 + lv / 10))
                body.update(level=g.level(), charName=g.char, meso=g.meso)
                if cmd.get("quests"):
                    body["quests"] = {str(q): 2 for q in cmd["quests"]} if g.level() and g.level() >= cmd.get("target", 99) - 1 else {}
            elif act == "rest":
                g.meso += int(rng.uniform(300, 1500) * args.step)
                body.update(level=g.level(), charName=g.char, meso=g.meso)
            elif act in ("finish", "switch"):
                if g.login in manual and manual[g.login] > now:
                    check("free", g.login, "꺼짐 신호를 껐는데 허브가 끄라고 해요 (" + str(cmd.get("reason")) + ")")
                g.on, g.cmd = False, None
                event(g.login, "들어옴 (" + (cmd.get("reason") or act) + ")")
                note({"account": g.pid, "stage": "LOGIN"}, False)
                continue
            r = fl.report(body)
            note(body, False)
            g.cmd = r["cmd"]
        # 3) 고장 신호 (에이전트가 본 것) -> 허브는 고장으로 V1에 보냄
        if fault_at and now >= fault_at:
            fault_at = None
            victim = cars[0]
            fl.on_ban([{"car": victim, "t": now, "kind": "perma"}])
            event(victim, "고장 신호", "fault")
        mirror.flush()
        # 4) 상태 비교: 허브 vs V1
        allv = v1.call("GET", "/api/all")
        vcars = {c["name"]: c for c in allv["cars"]}
        live = {x["name"]: x for x in allv.get("live") or []}
        sched_now = {b["car"]: b for b in (allv.get("schedule") or {}).get("blocks", []) if b["start"] <= now < b["end"]}
        snap = {"t": now, "cars": {}}
        for login, g in games.items():
            a = farm.s["accounts"].get(str(g.pid)) or {}
            vc = vcars.get(login) or {}
            stage_v1 = stage_of(vc, now, allv.get("terms") or {})
            hub_label = states.get(a.get("state"), a.get("state"))
            lr = live.get(login) or {}
            snap["cars"][login] = {
                "hub": a.get("state"), "hubLabel": hub_label, "v1": stage_v1, "on": g.on, "act": (g.cmd or {}).get("action"),
                "perf": vc.get("perf"), "speed": vc.get("speed"), "safety": vc.get("safety"),
                "perf_trait": vc.get("perf_trait"), "speed_trait": vc.get("speed_trait"), "safety_trait": vc.get("safety_trait"),
                "level": lr.get("level"), "to": lr.get("level_to"), "trait": lr.get("trait"), "points": lr.get("points"),
                "due": login in sched_now, "repair": bool(vc.get("repair")), "spare": bool(vc.get("spare")),
                "run": (a.get("run") or {}).get("n"), "runs": a.get("runs"),
            }
            s = snap["cars"][login]
            if login in manual and not vc.get("free_until"):   # V1이 꺼짐 신호 끄기를 풀었어요 (고장): 손으로 켠 것도 끝
                del manual[login]
                event(login, "꺼짐 신호 끄기 풀림 (V1)", "sim")
            if a.get("state") and a.get("state") != prev_state.get(login):
                event(login, f"허브 단계 {states.get(prev_state.get(login), prev_state.get(login) or '-')} → {hub_label}", "stage")
                prev_state[login] = a.get("state")
            if stage_v1 != prev_stage.get(login):
                event(login, f"V1 단계 {prev_stage.get(login) or '-'} → {stage_v1}", "v1stage")
                prev_stage[login] = stage_v1
            for k in ("perf", "speed", "safety"):
                t = vc.get(k + "_trait")
                if t and prev_trait.get((login, k)) != t:
                    pair = {"speed": "승부사", "perf": "모험가", "safety": "순항파"}[k] == t
                    event(login, f"{ {'perf': '퍼포먼스', 'speed': '스피드', 'safety': '안전'}[k]} 성격: {t}" + (" · 찰떡!" if pair else ""), "trait")
                    prev_trait[(login, k)] = t
            # 점검
            if not s["spare"] and not s["repair"] and hub_label and stage_v1 and hub_label != stage_v1 and a.get("state") not in ("BANNED", "ERROR"):
                check("stage", login, f"단계가 달라요: 허브 {hub_label}, V1 {stage_v1}", hold=3)
            if s["due"] and not g.on and not s["repair"]:
                check("idle", login, "스케줄 차례인데 안 달려요", hold=3)
            if g.on and not s["due"] and login not in manual and (g.cmd or {}).get("action") in ("level", "rest"):
                check("extra", login, "스케줄 밖인데 달려요 (30분 넘게)", hold=3)
            if g.on and s["repair"] and (g.cmd or {}).get("action") in ("level", "rest"):
                check("repair", login, "REPAIR인데 아직 달려요", hold=2)
            if login in expect:
                want_state, by = expect[login]
                if a.get("state") == want_state:
                    del expect[login]
                elif now >= by:
                    check("force", login, f"SIMULATION으로 바꾼 단계를 허브가 안 따라가요 (허브 {hub_label})")
                    del expect[login]
            if a.get("state") == "ERROR":
                check("error", login, "허브에서 PIT STOP: " + str(a.get("note") or ""))
            if lr.get("level_to") and lr.get("level") and lr["level"] >= 2 and not lr.get("trait"):
                check("trait", login, "기량을 키우는데 성격이 없어요")
        timeline.append(snap)
        clock.step(step)

    # 보낸 내용에 직업 이름 / 밴이 있는지
    blob = json.dumps(sent, ensure_ascii=False)
    for w in JOBS | {"밴", "ban", "BANNED"}:
        if w in blob:
            check("leak", None, f"V1에 보낸 내용에 '{w}'가 있어요")
    allv = v1.call("GET", "/api/all")
    keys = list(timeline[0]["cars"][cars[0]].keys()) if timeline else []
    every = max(1, (30 * MIN) // step)                 # 재생용은 30분마다 한 장 (점검은 매 틱으로 이미 끝남)
    frames = [[sn["t"], [[sn["cars"][c].get(k) for k in keys] for c in cars]] for sn in timeline[::every]]   # 칸 이름은 keys에 한 번만
    entry_of = {c: e["name"] + "-" + "ABC"[e["cars"].index(c)] for e in (allv.get("entries") or []) + (allv.get("repairs") or []) for c in e["cars"]}
    result = {"start": timeline[0]["t"] if timeline else None, "step": step, "days": args.days, "seed": args.seed, "cars": cars,
              "code": entry_of, "keys": keys, "frames": frames, "events": events, "checks": checks, "repairs": allv.get("repairs")}
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "sim.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, separators=(",", ":"))
    tpl = open(os.path.join(ROOT, "sim", "player.html"), encoding="utf-8").read()
    with open(os.path.join(args.out, "sim.html"), "w", encoding="utf-8") as f:       # 파일 하나로 열리는 재생 화면
        f.write(tpl.replace("/*SIM_DATA*/null", json.dumps(result, ensure_ascii=False, separators=(",", ":"))))
    with open(os.path.join(args.out, "index.html"), "w", encoding="utf-8") as f:     # sim.json을 옆에서 읽는 판 (올려서 볼 때)
        f.write(tpl)
    print(f"시뮬레이션 {args.days}일, CAR {len(cars)}대, 점검 {len(checks)}건")
    for c in checks:
        print(f"  [{c['kind']}] {c['car'] or '-'}: {c['text']} (x{c['n']}, 처음 {fmt(c['t'], result['start'])})")
    return 0


def stage_of(c: dict, now: int, terms: dict):
    """V1 schedule.js stageOf 그대로 (화면 · 스케줄이 쓰는 단계). 숫자는 V1이 주는 terms에서."""
    first, wait_h, target = terms.get("first", 15), terms.get("wait_h", 72), terms.get("target", 22)
    order, each = terms.get("order") or ["speed", "safety", "perf"], terms.get("missions_each", 2)
    if not c:
        return None
    if c.get("spare"):
        return "SPARE"
    if (c.get("perf") or 0) < first:
        return "NEWBIE"
    import datetime
    ra = c.get("ready_at")
    ready = int(datetime.datetime.fromisoformat(ra.replace("Z", "+00:00")).timestamp() * 1000) if ra else now
    if now - ready < wait_h * H:
        return "READY"
    if all((c.get(k) or 0) >= target and (c.get(k + "_missions") or 0) >= each for k in order):
        return "FINAL DAY"
    return "CHALLENGE WEEK"


def fmt(t: int, t0: int) -> str:
    d = (t - t0) / DAY
    return f"{int(d) + 1}일차 {int((t % DAY) / H):02d}:{int((t % H) / MIN):02d}"


if __name__ == "__main__":
    sys.exit(main())
