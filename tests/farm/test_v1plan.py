"""V1's PART schedule decides whose turn it is in a seat (fleet.set_v1plan, via v1sync)."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from farm import FarmStore
from fleet import Fleet
import v1sync
from secrets_store import SecretStore
from v1sync import V1Sync


def v1(cars=6, comps=2, entries=(("E1", "1", 1, 0), ("E2", "1", 2, 1)), check="승인"):
    return {"leagues": [{"name": "1", "no": 1, "tower": "T"}],
            "cars": [{"name": f"car{i}@m.com", "secret": f"PW{i}", "goal": dict(NEWBIE)} for i in range(cars)],
            "components": [{"name": f"10.0.0.{i}:80:u{i}:p{i}", "a": f"10.0.0.{i}", "b": "80", "c": f"u{i}", "d": f"p{i}"} for i in range(comps)],
            "entries": [{"name": n, "league": lg, "slot": s, "tower_check": check, "cars": [f"car{3 * k + j}@m.com" for j in range(3)],
                         "component": f"10.0.0.{k}:80:u{k}:p{k}"} for n, lg, s, k in entries]}

H = 3600_000
NEWBIE = {"stage": "NEWBIE", "skill": "perf", "level": 15, "missions": 0}
READY = {"stage": "READY", "skill": "perf", "level": None, "missions": 0}
WEEK = lambda skill, missions=0: {"stage": "CHALLENGE WEEK", "skill": skill, "level": 22, "missions": missions}
FINAL = {"stage": "FINAL DAY", "skill": None, "level": None, "missions": 0}


class T(unittest.TestCase):
    def setUp(self):
        self.farm = FarmStore(None)
        self.fl = Fleet(self.farm, SecretStore(os.path.join(tempfile.mkdtemp(), "s.enc"), "tok"))
        self.fl.set_pc({"pc": 1, "sessions": 3})
        self.now = self.fl._now()
        n = self.now
        self.data = v1(cars=7)              # car6 is in no ENTRY: a SPARE car
        self.data["schedule"] = {"blocks": [
            {"entry": "E1", "car": "car1@m.com", "letter": "B", "start": n - H, "end": n + H},
            {"entry": "E1", "car": "car0@m.com", "letter": "A", "start": n + H, "end": n + 3 * H},
            {"entry": "E1", "car": "car2@m.com", "letter": "C", "start": n - 5 * H, "end": n - 4 * H},
            {"entry": "E2", "car": "car6@m.com", "letter": "S", "start": n - H, "end": n + H},
            {"entry": "E2", "car": "car3@m.com", "letter": "A", "start": n + H, "end": n + 2 * H},
            {"entry": "E2", "car": "car4@m.com", "letter": "B", "start": n + 2 * H, "end": n + 3 * H},
            {"entry": "E2", "car": "car5@m.com", "letter": "C", "start": n + 3 * H, "end": n + 4 * H}]}
        self.good = self.data
        self.sync = V1Sync("http://v1", "t", self.fl, self.farm._lock, 999, get=lambda url: self.data)

    def slot_of(self, login):
        return self.fl._find_member(login)[0]

    def test_hub_decides_nothing_in_v1_mode(self):
        """Owner, 2026-12-08: the hub's own safety checks are on hold. A hold, a ban mark, an ERROR account or a quarantined proxy of
        the hub's own must not take an ENTRY off its track turn; only V1 does that (by taking the ENTRY out of its LEAGUE)."""
        self.sync.run_once()
        fl = self.fl
        on_turn = lambda: fl._scheduled("car1@m.com")[2] is not None
        self.assertTrue(on_turn())
        g = next(g for g in fl.f["groups"] if "car1@m.com" in g["accounts"])
        g["hold"] = {"t": self.now, "by": None, "proxy": g["proxy"], "why": "refused"}
        fl.f["roster"]["car0@m.com"].update(bad=True, badSrc="web", banKind="perma")
        fl.f["proxyQ"][g["proxy"]] = {"t": self.now, "until": self.now + 7 * 24 * H, "by": "car0@m.com", "group": "1-1"}
        fl._after_groups()
        self.assertEqual(fl._group_state(g), "ok")
        self.assertTrue(on_turn())
        # an agent report that shows a ban: passed on as it is, and nothing of the hub's own chain (hold / quarantine / delete queue)
        sent = []
        fl.on_ban = sent.extend
        fl.f["proxyQ"].clear(); g.pop("hold"); fl.f["roster"]["car0@m.com"].pop("bad")
        fl.f["roster"]["car2@m.com"]["profName"] = "card-c2"
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True,
                     "profiles": [{"name": "card-c2", "banned": True, "ban": "Perma ban"}]})
        self.assertEqual([x["car"] for x in sent], ["car2@m.com"])
        self.assertEqual(fl.f["proxyQ"], {}); self.assertEqual(fl.f["delQ"], {}); self.assertFalse(g.get("hold"))
        self.assertTrue(on_turn())
        # V1 takes the ENTRY out -> its cars leave
        self.data = dict(self.good, entries=[e for e in self.good["entries"] if e["name"] != "E1"])
        self.data["schedule"] = {"blocks": [b for b in self.good["schedule"]["blocks"] if b["entry"] != "E1"]}
        self.sync.run_once()
        self.assertFalse(on_turn())

    def test_entry_profiles_created_by_themselves(self):
        """Owner, 2026-12-09: an ENTRY set to 등록 in V1 gets its profiles (the hub only carries it out), at most 25 creates an hour (old HERV rule),
        from the tower of its own LEAGUE only, with the ENTRY's COMPONENTS as proxy."""
        import fleet as F
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        self.assertEqual(fl._create_ops(1), [])                       # nothing before 등록 in V1
        self.assertIn("error", fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"}))   # no hub-side button in V1 mode
        for e in self.data["entries"]:
            e["register"] = True
        self.sync.run_once()
        self.assertEqual(fl._create_ops(2), [])                       # LEAGUE 2's tower: none of its ENTRYs
        op = fl._create_ops(1)[0]
        self.assertEqual((op["op"], op["login"], op["name"]), ("create", "car0@m.com", "1-1-A"))
        self.assertEqual((op["proxy"]["ip"], op["password"]), ("10.0.0.0", "PW0"))
        self.assertEqual(fl._create_ops(1), [])                       # never two at once (15..75 s apart)
        fl.report({"pc": 1, "event": "op_result", "op": "create", "login": "car0@m.com", "ok": True, "profileId": 70})
        made = {"car0@m.com"}
        for _ in range(40):
            t[0] += F.PROV_GAP_MAX_MS
            for o in fl._create_ops(1):
                made.add(o["login"])
                fl.report({"pc": 1, "event": "op_result", "op": "create", "login": o["login"], "ok": True, "profileId": 71 + len(made)})
        self.assertEqual(made, {f"car{i}@m.com" for i in range(6)})   # SPARE car6 is in no ENTRY: no profile
        fl.f["prov"]["times"] = [t[0]] * F.PROV_PER_HOUR             # this hour is full
        fl.f["roster"]["car5@m.com"]["profileId"] = None
        fl.f["profiles"] = [{"id": e["profileId"], "name": e["provName"], "running": False}      # what the tower's list shows
                            for e in fl.f["roster"].values() if e.get("profileId") is not None]
        t[0] += F.PROV_GAP_MAX_MS
        self.assertEqual(fl._create_ops(1), [])
        st = fl.v1_register_status(t[0])
        self.assertEqual((st["hour"], st["max"], st["left"]), (25, 25, 1))
        self.assertNotIn("car5@m.com", st["cars"])
        self.assertIn("car0@m.com", st["cars"])
        t[0] += H
        for e in self.data["entries"]:
            e["register"] = False                                     # 등록 멈춤 in V1
        self.sync.run_once()
        self.assertEqual(fl._create_ops(1), [])
        self.data["entries"][1]["register"] = True
        self.sync.run_once()
        self.assertEqual(fl._create_ops(1)[0]["login"], "car5@m.com")

    def test_entry_own_spare_car(self):
        """Owner, 2026-12-09: ENTRY = 3 CAR + its own SPARE CAR. The SPARE gets the ENTRY's COMPONENTS, its profile on 출전 등록
        ("<league>-<slot>-S"), plays only in its ENTRY's seat by V1's S blocks, and takes no seat of its own."""
        import fleet as F
        self.data["entries"][1]["spare"] = "car6@m.com"
        for e in self.data["entries"]:
            e["register"] = True
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        g = next(g for g in fl.f["groups"] if g["n"] == 2)
        self.assertEqual(g["spare"], "car6@m.com")
        self.assertEqual(fl.f["roster"]["car6@m.com"]["proxy"], "10.0.0.1:80")
        self.assertIsNone(self.slot_of("car6@m.com"))                   # no seat of its own
        self.assertEqual(fl._plan_slot("car6@m.com", t[0]), fl.f["slots"]["1-2"])
        made = {}
        for _ in range(40):
            t[0] += F.PROV_GAP_MAX_MS
            for o in fl._create_ops(1):
                made[o["login"]] = (o["name"], o["proxy"]["ip"])
                fl.report({"pc": 1, "event": "op_result", "op": "create", "login": o["login"], "ok": True, "profileId": 80 + len(made)})
        self.assertEqual(made["car6@m.com"], ("1-2-S", "10.0.0.1"))
        self.assertIn("car6@m.com", fl.v1_register_status(t[0])["cars"])
        # V1 takes the SPARE off the ENTRY: it loses the COMPONENTS
        del self.data["entries"][1]["spare"]
        self.sync.run_once()
        self.assertIsNone(g.get("spare"))
        self.assertEqual(fl.f["roster"]["car6@m.com"]["proxy"], "")

    def test_components_swap_is_fitted_for_entries_on_track(self):
        """V1 swaps an ENTRY's COMPONENTS: for an ENTRY set to 출전 the hub puts the new one on its existing profiles (one at a time,
        never on a running one), and tells V1 which CARs are still being fitted."""
        import fleet as F
        for e in self.data["entries"]:
            e["register"] = True
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        for i in range(6):                                            # profiles exist already, carrying the old COMPONENTS
            fl.f["roster"][f"car{i}@m.com"]["profileId"] = 100 + i
        fl.f["proxies"] = [{"id": 1, "ip": "10.0.0.0", "port": 80}, {"id": 2, "ip": "10.0.0.1", "port": 80}]
        fl.f["profiles"] = [{"id": 100 + i, "name": f"p{i}", "running": False, "proxyId": 1 if i < 3 else 2} for i in range(6)]
        self.data["components"].append({"name": "10.0.0.9:80:u9:p9", "a": "10.0.0.9", "b": "80", "c": "u9", "d": "p9"})
        self.data["entries"][0]["component"] = "10.0.0.9:80:u9:p9"
        self.sync.run_once()
        self.assertEqual(fl.v1_register_status(t[0])["fitting"], ["car0@m.com", "car1@m.com", "car2@m.com"])
        self.assertEqual(fl._proxy_ops(2), [])                        # not LEAGUE 2's
        t[0] += F.PROV_GAP_MAX_MS
        op = fl._proxy_ops(1)[0]
        self.assertEqual((op["op"], op["profile"], op["proxy"]["ip"]), ("proxy", 100, "10.0.0.9"))
        self.data["entries"][0]["register"] = False                   # 출전 멈춤: nothing more is fitted
        self.sync.run_once()
        t[0] += F.PROV_GAP_MAX_MS + F.LAUNCH_RETRY_MS
        self.assertEqual(fl._proxy_ops(1), [])

    def test_turn_follows_v1(self):
        out = self.sync.run_once()
        self.assertEqual(out.get("plan"), 7, out)
        s1 = self.slot_of("car0@m.com")
        self.assertIsNotNone(s1, self.fl.f["slots"])
        self.assertEqual(self.fl._turn(s1, self.now), "car1@m.com")
        loc = self.fl._locate(s1, self.now)
        self.assertEqual((loc["cur"]["login"], loc["next"]["login"]), ("car1@m.com", "car0@m.com"))
        _, _, win = self.fl._scheduled("car1@m.com")
        self.assertEqual(win["end"], self.now + H)
        self.assertIsNone(self.fl._scheduled("car0@m.com")[2])           # not its turn: it closes
        # SPARE car: no seat of its own, plays in E2's seat during its block, and E2's own cars wait
        s2 = self.slot_of("car3@m.com")
        self.assertEqual(self.fl._turn(s2, self.now), "car6@m.com")
        slot, idx, win = self.fl._scheduled("car6@m.com")
        self.assertIs(slot, s2); self.assertIsNone(idx); self.assertIsNotNone(win)
        self.assertIn("car6@m.com", self.fl._seat_others(s2, "car3@m.com"))
        self.assertIsNone(self.fl._scheduled("car3@m.com")[2])

    def test_safety_on_hold(self):
        self.sync.run_once()
        s1 = self.slot_of("car0@m.com")
        self.fl.f["roster"]["car1@m.com"]["bad"] = "ban"                  # ban mark: on hold, V1 decides
        self.assertEqual(self.fl._turn(s1, self.now), "car1@m.com")

    def test_no_fallback_and_alert(self):
        told = []
        class Hook:
            def send(self, t): told.append(t); return True
        self.fl.hook = Hook()
        self.sync.run_once()
        s1 = self.slot_of("car0@m.com")
        self.data = {"cars": []}                                          # V1 broken
        self.sync._since -= v1sync.ALERT_AFTER_S + 1
        self.assertIn("error", self.sync.run_once())
        self.assertEqual(len(told), 1); self.assertIn("못 받고", told[0])
        self.sync.run_once(); self.assertEqual(len(told), 1)             # told once
        self.assertTrue(self.fl._plan_on())                               # still V1's last schedule, not the own plan
        self.assertEqual(self.fl._turn(s1, self.now), "car1@m.com")
        self.assertIsNone(self.fl._turn(s1, self.now + 10 * H))          # past V1's blocks: nobody, no own plan
        self.data = self.good
        self.sync.run_once(); self.assertIn("다시", told[-1])

    def test_no_schedule_from_v1(self):
        del self.data["schedule"]
        self.assertIn("schedule", self.sync.run_once()["error"])
        self.assertTrue(self.fl._plan_on())
        self.assertIsNone(self.fl._turn(self.fl.f["slots"][next(iter(self.fl.f["slots"]))], self.now))



class Sim(T):
    """V1 SIMULATION 탭: 단계 바꾸기(force)와 꺼짐 신호 끄기(free_until)."""

    def iso(self, ms):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat().replace("+00:00", "Z")

    def test_free_car_is_not_closed(self):
        self.sync.run_once()
        self.assertIsNone(self.fl._scheduled("car0@m.com")[2])           # not its turn
        self.assertEqual(self.fl._v1_free("car0@m.com", self.now), 0)
        self.data["cars"][0]["free_until"] = self.iso(self.now + H)
        self.sync.run_once()
        self.assertEqual(self.fl._v1_free("car0@m.com", self.now), self.now + H)
        self.assertEqual(self.fl._v1_free("car1@m.com", self.now), 0)

    def test_force_is_v1s_own_business(self):
        """단계 바꾸기 changes V1's own numbers; the hub runs no action for it and only follows the stage V1 sends."""
        self.sync.run_once()
        self.data["cars"][0]["force"] = {"id": "x1", "to": "FINAL DAY", "at": self.iso(self.now)}
        self.fl.f["profiles"] = [{"id": 900, "name": "car0@m.com", "running": False, "proxyId": None}]
        self.fl._match()
        from farm import _new_account
        self.farm.s["accounts"]["900"] = _new_account("900", "car0@m.com")
        self.sync.run_once()
        self.assertEqual(self.farm.s["accounts"]["900"]["state"], "NEW")
        self.assertNotIn("car0@m.com", self.fl.f.get("v1force") or {})
        self.data["cars"][0]["goal"] = dict(FINAL)
        self.sync.run_once()
        self.assertEqual(self.farm.s["accounts"]["900"]["state"], "COMPLETE")

    def test_racer_swap_from_agent(self):
        """Owner, 2026-12-09: the agent's RACER 전환 test button. The chosen RACER of the ENTRY runs (the one on its V1 turn closes),
        only for the minutes given, then V1's schedule again. Only a RACER of that ENTRY; the hub picks nobody itself."""
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        turn = lambda login: fl._scheduled(login)[2] is not None
        seat = "%d-%d" % (self.slot_of("car1@m.com")["pc"], self.slot_of("car1@m.com")["n"])
        self.assertTrue(turn("car1@m.com")); self.assertFalse(turn("car2@m.com"))
        self.assertIn("error", fl.swap_set({"seat": seat, "car": "car3@m.com", "minutes": 10}))   # not of this ENTRY
        self.assertIn("error", fl.swap_set({"seat": seat, "car": "car2@m.com", "minutes": 1}))
        self.assertIn("error", fl.swap_set({"seat": "9-9", "car": "car2@m.com", "minutes": 10}))
        self.assertTrue(fl.swap_set({"seat": seat, "car": "car2@m.com", "minutes": 10})["ok"])
        self.assertTrue(turn("car2@m.com")); self.assertFalse(turn("car1@m.com"))
        other = self.slot_of("car3@m.com")
        self.assertEqual(fl._plan_turn(other, t[0]), "car6@m.com")    # other ENTRYs: V1 as before (SPARE car6 block)
        t[0] += 11 * 60_000                                            # time is up: V1's schedule again by itself
        self.assertTrue(turn("car1@m.com")); self.assertFalse(turn("car2@m.com"))
        fl.swap_set({"seat": seat, "car": "car0@m.com", "minutes": 30})
        self.assertTrue(turn("car0@m.com"))
        fl.swap_set({"seat": seat, "off": True})                        # ended early
        self.assertTrue(turn("car1@m.com"))

    def test_agent_view(self):
        """The agent window's 현황: each ENTRY with its RACERs, who runs now and V1's blocks of that ENTRY (state only)."""
        self.sync.run_once()
        v = self.fl.agent_view(self.now)
        self.assertTrue(v["v1"]); self.assertTrue(v["hasPlan"])
        e1 = next(s for s in v["seats"] if s["entry"] == "E1")
        self.assertEqual(e1["turn"], 1)
        self.assertEqual([m["login"] for m in e1["members"]], ["car0@m.com", "car1@m.com", "car2@m.com"])
        self.assertEqual(sorted(b["idx"] for b in e1["plan"]), [0, 1])        # car2's block ended 4 h ago: not shown
        e2 = next(s for s in v["seats"] if s["entry"] == "E2")
        self.assertTrue(e2["spare"]); self.assertIsNone(e2["turn"])
        self.assertIsNone(e2["spareCar"])                               # car6 runs E2's S block but is not E2's own SPARE CAR
        self.data["entries"][1]["spare"] = "car6@m.com"; self.sync.run_once()
        e2 = next(s for s in self.fl.agent_view(self.now)["seats"] if s["entry"] == "E2")
        self.assertEqual(e2["spareCar"]["login"], "car6@m.com")
        self.assertTrue(any(b["spare"] for b in e2["plan"]))
        # 기량 name from naming.json (the job name never shows)
        import json
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "naming.json"), encoding="utf-8") as fh:
            naming = json.load(fh)
        a = self.farm.s["accounts"].setdefault("900", {"id": "900", "name": "car1@m.com"})
        self.fl.f["roster"]["car1@m.com"]["profileId"] = 900
        a.update(level=12, state="ON", run={"n": 1, "main": False, "class": "전사"})
        m = next(s for s in self.fl.agent_view(self.now, naming)["seats"] if s["entry"] == "E1")["members"][1]
        self.assertEqual((m["level"], m["skill"]), (12, "speed"))
        self.assertNotIn("trait", m)                                     # no RACER 성격 any more (형, 2026-12-12)
        self.assertNotIn("전사", json.dumps(m, ensure_ascii=False))

    def test_agent_quick_look_hands_out_due_launches(self):
        """형 (2026-12-09): Launch was pressed late. The agent's 5-second look now gets the schedule's due launches too, not only
        with the next full read; each one still only once per LAUNCH_RETRY_MS."""
        import fleet as F
        self.sync.run_once()
        fl, t = self.fl, [self.now + 2 * F.SPREAD_MAX_MS]
        fl._now = lambda: t[0]
        fl._boot = 0
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": []})
        fl.f["issued"].clear()                                         # as if it became due only after that full read
        got = fl.web_sync({"ask": True})["launch"]
        self.assertIn("car1@m.com", [x["login"] for x in got])
        self.assertEqual([x for x in fl.web_sync({"ask": True})["launch"] if x["login"] == "car1@m.com"], [])

    def test_agent_view_says_why_not_running(self):
        """형 (2026-12-09): "why is it 출발 대기?" The 현황 shows the reason, in the order the launch is checked."""
        import fleet as F
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        why = lambda: next(s for s in fl.agent_view(t[0])["seats"] if s["entry"] == "E1")["why"]
        self.assertEqual(why(), "에이전트 꺼짐 · 연결 없음")
        fl._boot = t[0]                                               # the hub just started: no spreading delay in V1 mode
        self.assertEqual(fl._launch_at("car1@m.com", self.slot_of("car1@m.com"), t[0] - 5), t[0] - 5)
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": []})
        self.assertEqual(why(), "출발 넘김")                           # handed out at once by V1's block
        fl.web_sync({"ask": True, "launchDone": [{"login": "car1@m.com", "ok": True}]})
        self.assertEqual(why(), "켜지는 중 (1번 누름)")
        for _ in range(2):                                            # never started: pressed again every 2 min, not every 10
            t[0] += F.LAUNCH_RETRY_MS
            fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": []})
            fl.web_sync({"ask": True, "launchDone": [{"login": "car1@m.com", "ok": True}]})
        self.assertEqual(why(), "3번 눌렀는데 안 켜짐 · 2분마다 다시")

    def test_agent_view_says_why_the_agent_shows_nothing(self):
        """Today "에이전트 못 읽음" stood for hours with nothing to tell why. Now it says which: the agent is closed, its Violet
        login is gone (it says so itself), its reads fail, or the LEAGUE's computer is off / not on the site under its number."""
        import fleet as F
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        why = lambda: next(s for s in fl.agent_view(t[0])["seats"] if s["entry"] == "E1")["why"]
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": []})
        t[0] += F.WEB_ALIVE_MS + 60_000
        self.assertEqual(why(), "에이전트 꺼짐 · 연결 없음 (4분째)")
        self.assertEqual(fl.web_sync({"ask": True, "noTasks": True, "note": "login"}), {"ok": True})     # nothing handed out
        self.assertEqual(why(), "Violet 로그인 풀림 · 에이전트 창에서 다시 로그인 (4분째)")
        self.assertIn('"note": "login"', fl.status_line(t[0]))
        fl.web_sync({"ask": True, "noTasks": True, "note": "read_fail", "msg": "Timeout 30000ms exceeded"})
        self.assertEqual(why(), "에이전트가 Violet 화면을 못 읽음: Timeout 30000ms exceeded (4분째)")
        fl.web_sync({"computers": [{"name": "PC1", "online": True}, {"name": "2", "online": True}], "complete": True, "profiles": []})
        self.assertEqual(why(), "Violet에 컴퓨터 '1'가 없어요 (컴퓨터 이름 = LEAGUE 번호) · 있는 이름: PC1")
        fl.web_sync({"computers": [{"name": "1", "online": False}], "complete": True, "profiles": []})
        self.assertEqual(why(), "LEAGUE 1 컴퓨터 꺼짐 (Violet)")
        t[0] += 60_000
        fl.web_sync({"ask": True})                                    # it still talks, but no full read for 4 minutes
        t[0] += F.WEB_ALIVE_MS
        fl.web_sync({"ask": True})
        self.assertEqual(why(), "에이전트가 Violet 컴퓨터 목록을 못 읽음 (4분째)")

    def test_agent_view_counts_only_real_presses(self):
        """형 (2026-12-09): "9번 눌러도 안 켜졌다는데 누른 것 같지 않아". The hub counted its hand-outs as presses. Now the agent says
        what really happened to each one, and the 현황 shows that instead."""
        import fleet as F
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        why = lambda: next(s for s in fl.agent_view(t[0])["seats"] if s["entry"] == "E1")["why"]
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": []})
        fl.web_sync({"ask": True, "launchDone": [{"login": "car1@m.com", "ok": False, "why": "nocard"}]})
        self.assertEqual(why(), "카드 못 찾음 '1-1-B'")
        for code, text in (("offline", "LEAGUE 컴퓨터 꺼짐"), ("dry", "에이전트 '스케줄대로 출발' 꺼짐")):
            fl.web_sync({"ask": True, "launchDone": [{"login": "car1@m.com", "ok": False, "why": code}]})
            self.assertEqual(why(), text)
        self.assertEqual(int(fl.f["roster"]["car1@m.com"].get("webPress") or 0), 0)
        t[0] += F.LAUNCH_RETRY_MS                                      # handed out again, the agent never answers (old agent)
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": []})
        t[0] += 31_000
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": []})
        self.assertEqual(why(), "넘겼는데 에이전트 답 없음")

    def test_launch_uses_v1_racer_code(self):
        """형 (2026-12-09): the agent looked for '2-1-B' or an e-mail while the card is named 1-2-B, V1's RACER code. In V1 mode
        the card to press is always the CAR's V1 code (<LEAGUE>-<ENTRY>-A|B|C|S), not the login or the name it was created with."""
        import fleet as F
        self.sync.run_once()
        fl, t = self.fl, [self.now + 2 * F.SPREAD_MAX_MS]
        fl._now = lambda: t[0]
        fl.f["roster"]["car1@m.com"]["profName"] = "2-1-B"            # created while the CAR was in another ENTRY
        self.assertEqual(fl._card_name("car1@m.com"), "1-1-B")
        res = fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True,
                           "profiles": [{"name": "1-1-B", "email": "ca***@m.com"}, {"name": "2-1-B", "email": "zz***@m.com"}]})
        got = [x for x in res.get("launch", []) + fl.web_sync({"ask": True})["launch"] if x["login"] == "car1@m.com"]
        self.assertEqual([x["profile"] for x in got], ["1-1-B"])


    def test_agent_view_shows_the_step_in(self):
        """형 (2026-12-09): getting in through the worker (LOGIN -> WINDIA -> 기량) is not smooth. 현황 shows where a running RACER is."""
        self.sync.run_once()
        fl = self.fl
        a = self.farm.s["accounts"].setdefault("900", {"id": "900", "name": "1-1-B"})
        fl.f["roster"]["car1@m.com"]["profileId"] = 900
        a.update(lastSeen=self.now, stage="LOGIN")
        self.farm.s["events"].append({"t": self.now, "level": "info", "msg": "login button clicked", "account": "1-1-B"})
        where = lambda: next(m for s in fl.agent_view(self.now)["seats"] if s["entry"] == "E1" for m in s["members"] if m and m["login"] == "car1@m.com").get("where")
        self.assertEqual(where(), "LOGIN 화면 · login button clicked")
        a["stage"] = "CHARACTER_SELECT"
        self.assertTrue(where().startswith("기량 고르는 중"))
        a["stage"] = "FIELD"
        self.assertIsNone(where())


    def test_error_mark_never_keeps_a_racer_waiting(self):
        """형 (2026-12-09): 1-1-B got in up to character select (0 characters) and the hub said "idle" for ever while V1 had it on
        its turn. A hub ERROR / switched-off mark is on hold in V1 mode: the RACER carries on (creates its 기량), and new failures
        do not mark it ERROR again."""
        self.sync.run_once()
        fl = self.fl
        a = self.farm.s["accounts"].setdefault("900", {"id": "900", "name": "car1@m.com"})
        import farm as FM
        a.update({k: v for k, v in FM._new_account("900", "car1@m.com").items() if k not in a})
        fl.f["roster"]["car1@m.com"]["profileId"] = 900
        a.update(state="ERROR", note="create failed", fails=3, enabled=False)
        cmd = fl._decide("900", 1)
        self.assertEqual((cmd["action"], cmd.get("needCreate")), ("level", True))
        self.assertEqual((a["state"], a["enabled"]), ("NEW", True))
        for _ in range(5):
            self.farm._set_error(a, "create failed", False)
        self.assertEqual(a["state"], "NEW")


class Relay(T):
    """형 (2026-12-09): the hub is only the switchboard between V1 and the Lua / the agent. Nothing of its own (a stop, a hold, a
    mark, daily hours, a transfer command) may start, stop or keep a RACER in V1 mode, and without V1's schedule it decides nothing."""

    def acct(self, login, pid, **kw):
        import farm as FM
        a = self.farm.s["accounts"].setdefault(str(pid), FM._new_account(str(pid), login))
        self.fl.f["roster"][login]["profileId"] = pid
        a.update(kw)
        return a

    def agent_on(self):
        return self.fl.web_sync({"computers": [{"name": "1", "online": True}], "profiles": [], "complete": True})

    def test_a_stop_left_from_before_stops_nothing(self):
        self.sync.run_once()
        fl = self.fl
        fl.f["halt"] = {"on": True, "t": self.now, "reason": "old"}
        self.acct("car1@m.com", 901)
        self.assertIn("car1@m.com", [x["login"] for x in self.agent_on()["launch"]])               # its Launch is still handed out
        self.assertEqual(fl._decide("901", 1)["action"], "level")                                     # and it is not told to close
        self.assertNotIn("halt", [r["k"] for r in fl._preflight(self.now)])

    def test_manual_hold_and_seat_only_test_do_nothing(self):
        self.sync.run_once()
        fl = self.fl
        fl._hold_until = self.now + H                                    # 수동 시험 left on: off-turn games must still close
        self.acct("car0@m.com", 900)
        self.assertEqual(fl._decide("900", 1)["action"], "finish")
        fl.f["fast"] = {"seat": "1-2", "ms": 600_000, "t0": self.now - 1, "until": self.now + H, "only": True}
        self.assertIn("car1@m.com", [x["login"] for x in self.agent_on()["launch"]])               # seat 1-1 still starts

    def test_no_schedule_means_no_decision(self):
        fl = self.fl
        self.sync.run_once()
        a = self.acct("car0@m.com", 900, activity="leveling", charName="Abcd", needCreate=False)   # running, off its turn
        fl.v1plan = None                                                 # the hub restarted: V1 not read yet
        self.assertEqual(fl._decide("900", 1)["action"], "level")        # it is not closed: the hub does not know
        b = self.acct("car2@m.com", 902)
        self.assertEqual(fl._decide("902", 1), {"action": "idle", "reason": "no_v1"})              # and nothing new is started
        self.assertEqual(self.agent_on()["launch"], [])
        self.assertIn("V1 스케줄 못 받음", fl.agent_view(self.now)["seats"][0]["why"])
        self.assertFalse(next(r for r in fl._preflight(self.now) if r["k"] == "plan_known")["ok"])
        self.sync._etag = ""
        self.sync.run_once()                                             # V1 is back: its schedule again
        self.assertEqual(fl._decide("900", 1)["action"], "finish")
        # the day of the last schedule is over and V1 cannot be read: unknown again (not "nobody's turn")
        fl.v1plan["day"] -= 1
        self.assertEqual(fl._decide("902", 1)["reason"], "no_v1")
        fl.v1_seen(self.now)                                             # a "nothing changed" never makes yesterday's blocks today's
        self.assertEqual(fl._decide("902", 1)["reason"], "no_v1")
        self.sync._etag = ""
        self.sync.run_once()                                             # V1's schedule of today: known again
        self.assertEqual(fl._decide("900", 1)["action"], "finish")

    def test_midnight_closes_nothing(self):
        """A schedule V1 made a moment before midnight (UTC) that arrives after it is yesterday's: every block in it is over, and
        taken as today's it told every game to close for a second. Until V1's new day comes the hub decides nothing."""
        fl = self.fl
        day = 86_400_000
        t = [(self.now // day + 1) * day + 300]                          # 0.3 s after midnight
        fl._now = self.farm._now = lambda: t[0]
        made = t[0] - 600                                                # V1 made it at 23:59:59.7
        self.data["schedule"] = {"now": made, "day": "yesterday", "blocks": [
            {"entry": "E1", "car": "car1@m.com", "letter": "B", "start": made - H, "end": t[0] - 300}]}
        self.sync.run_once()
        a = self.acct("car1@m.com", 901, activity="leveling", charName="Abcd", needCreate=False)
        self.assertEqual(fl._decide("901", 1)["action"], "level")       # not closed: V1's new day is on its way
        self.assertEqual(fl._last_cmd["901"]["action"], "level")
        self.assertFalse([e for e in self.farm.s["events"] if "V1 스케줄을 못 받아서" in e["msg"]])   # and nothing alarming said
        self.data["schedule"] = {"now": t[0] + 500, "day": "today", "blocks": [
            {"entry": "E1", "car": "car1@m.com", "letter": "B", "start": t[0] - 300, "end": t[0] + H}]}
        self.sync.run_once()
        self.assertEqual(fl._decide("901", 1)["action"], "level")       # its block of the new day: it goes on

    def test_ready_runs_as_long_as_v1_says(self):
        """No daily hours of the hub's own: a READY (WAIT here) RACER rests-runs to the end of V1's block."""
        self.sync.run_once()
        fl = self.fl
        a = self.acct("car1@m.com", 901, state="WAIT", charName="Abcd", needCreate=False, waitSince=self.now - 5 * H,
                      waitUntil=self.now + 60 * H, dayN=self.now // 86_400_000, dayMs=20 * H, dayDone=self.now // 86_400_000)
        self.data["cars"][1]["goal"] = dict(READY)
        self.sync.run_once()
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["action"], cmd["runUntil"]), ("rest", self.now + H))

    def test_hub_marks_do_not_keep_components_off(self):
        self.sync.run_once()
        fl = self.fl
        fl.f["proxyQ"]["10.0.0.0:80"] = {"t": self.now, "until": self.now + 99 * H, "by": "x", "group": None}
        fl.f["proxyBad"]["10.0.0.0:80"] = {"t": self.now}
        self.assertFalse(fl._px_blocked("10.0.0.0:80"))

    def test_no_slot_does_not_end_a_racer(self):
        self.sync.run_once()
        a = self.acct("car1@m.com", 901)
        self.fl._decide("901", 1)
        self.fl.report({"pc": 1, "account": 901, "event": "error", "code": "no_slot", "msg": "no empty character slot"})
        self.assertEqual(a["state"], "NEW")
        self.assertIn("기량 자리", a["note"])

    def test_entries_the_hub_cannot_take_are_said(self):
        self.data["entries"].append({"name": "E9", "league": "1", "slot": 3, "cars": ["car6@m.com"], "component": "10.0.0.1:80:u1:p1"})
        out = self.sync.run_once()
        self.assertEqual((out["skipped"], out["skippedNames"]), (1, "E9"))
        self.data["entries"][-1]["league"] = ""                          # in no LEAGUE (REPAIR): V1 does not want it run, nothing to say
        self.sync._etag = ""
        self.assertEqual(self.sync.run_once()["skipped"], 0)


class Stage(Relay):
    """형 (2026-12-09): V1 is the only place that counts stages. The hub has no 15 / 72 h / 22 of its own: it follows the stage, the 기량,
    the target level and the 임무 V1 sends for each CAR, in the order V1 gives them (기량 2 -> 3 -> 1)."""

    def goal(self, g, i=1):
        self.data["cars"][i]["goal"] = dict(g)
        self.sync.run_once()

    def test_the_whole_way_follows_v1(self):
        self.sync.run_once()
        fl = self.fl
        a = self.acct("car1@m.com", 901)
        self.farm.update_settings({"runQuests": [1001, 1002]})
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["action"], cmd["target"], cmd["needCreate"], cmd["quests"]), ("level", 15, True, []))
        self.farm.report({"account": "901", "event": "char_created", "charName": "Perf1"}, decide=lambda aid: {})
        # level 30 reported: the hub ends nothing by itself
        self.farm.report({"account": "901", "event": "heartbeat", "level": 30, "charName": "Perf1"}, decide=lambda aid: {})
        self.assertEqual((a["state"], a["activity"]), ("NEW", "leveling"))
        self.goal(READY)
        cmd = fl._decide("901", 1)
        self.assertEqual((a["state"], cmd["action"], cmd["charName"], cmd["runUntil"]), ("WAIT", "rest", "Perf1", self.now + H))
        a["waitUntil"] = self.now - H                       # an old timer of the hub's own: nothing happens
        fl._decide("901", 1)
        self.assertEqual(a["state"], "WAIT")
        self.goal(WEEK("speed", 2))                         # 기량 2: a new one, to 22, with the 임무
        cmd = fl._decide("901", 1)
        self.assertEqual((a["state"], cmd["action"], cmd["target"], cmd["needCreate"], cmd["quests"]), ("ON", "level", 22, True, [1001, 1002]))
        self.farm.report({"account": "901", "event": "char_created", "charName": "Speed1"}, decide=lambda aid: {})
        self.farm.report({"account": "901", "event": "heartbeat", "level": 22, "charName": "Speed1", "quests": {"1001": 2, "1002": 2}}, decide=lambda aid: {})
        self.assertEqual((a["state"], a["charName"], a["skill"]), ("ON", "Speed1", "speed"))      # still V1's call
        self.goal(WEEK("safety", 2))
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], cmd["charName"], a["skill"], a["quests"]), (True, None, "safety", {}))
        self.farm.report({"account": "901", "event": "char_created", "charName": "Safe1"}, decide=lambda aid: {})
        self.goal(WEEK("perf", 2))                          # 기량 1 again: the first one, no new 기량
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], cmd["charName"], cmd["target"]), (False, "Perf1", 22))
        self.goal(FINAL)
        self.assertEqual(fl._decide("901", 1)["action"], "idle")
        self.assertEqual(a["state"], "COMPLETE")

    def test_first_skill_of_an_old_wait_is_kept(self):
        """An account the old hub put into WAIT kept the first 기량's name with needCreate on. It must still be 기량 1 at the end
        of CHALLENGE WEEK (2 -> 3 -> 1), not a new one from level 1."""
        self.sync.run_once()
        fl = self.fl
        a = self.acct("car1@m.com", 901, state="WAIT", charName="Perf0", needCreate=True, **{"class": "궁수"})
        self.goal(READY)
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["action"], cmd["charName"]), ("rest", "Perf0"))
        self.goal(WEEK("speed"))
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], cmd["charName"]), (True, None))
        self.farm.report({"account": "901", "event": "char_created", "charName": "Speed1"}, decide=lambda aid: {})
        self.goal(WEEK("safety"))
        fl._decide("901", 1)
        self.farm.report({"account": "901", "event": "char_created", "charName": "Safe1"}, decide=lambda aid: {})
        self.goal(WEEK("perf"))
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], cmd["charName"], "class" in cmd), (False, "Perf0", False))   # no job goes to the worker (형, 2026-12-12)

    def test_made_skill_with_no_known_job_is_played_not_made_again(self):
        self.sync.run_once()
        fl = self.fl
        a = self.acct("car1@m.com", 901, charName="Perf9", needCreate=False, chars={"speed": {"name": "Speed1", "class": None}})
        cmd = fl._decide("901", 1)                                       # NEWBIE with a made 기량 and no job known
        self.assertEqual((cmd["action"], cmd["needCreate"], cmd["charName"]), ("level", False, "Perf9"))
        self.goal(WEEK("speed"))
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["action"], cmd["needCreate"], cmd["charName"]), ("level", False, "Speed1"))
        a["chars"]["safety"] = {"name": "Safe1", "class": "궁수"}
        self.goal(WEEK("safety"))
        cmd = fl._decide("901", 1)                                       # a job only the record had: its leveling profile is used
        self.assertEqual((cmd["needCreate"], cmd["charName"], "class" in cmd), (False, "Safe1", False))

    def test_newbie_from_simulation_is_a_new_slot(self):
        """V1 SIMULATION NEWBIE (새 슬롯): V1 sets its numbers back; the hub forgets the 기량 it knew (once per command)."""
        from datetime import datetime, timezone
        self.sync.run_once()
        fl = self.fl
        a = self.acct("car1@m.com", 901, state="ON", charName="Speed1", needCreate=False, skill="speed",
                      chars={"perf": {"name": "Perf1", "class": "전사"}, "speed": {"name": "Speed1", "class": "궁수"}})
        self.goal(WEEK("speed"))
        iso = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat().replace("+00:00", "Z")
        self.data["cars"][1]["force"] = {"id": "f1", "to": "NEWBIE", "at": iso(self.now)}
        self.goal(NEWBIE)
        self.assertEqual((a["chars"], a["charName"]), ({}, None))
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["action"], cmd["needCreate"], cmd["target"]), ("level", True, 15))
        self.assertEqual((a["state"], a["skill"]), ("NEW", "perf"))
        self.farm.report({"account": "901", "event": "char_created", "charName": "Perf2"}, decide=lambda aid: {})
        self.data["cars"][1]["perf"] = 2
        self.sync.run_once()                                             # the same command again: done once only
        self.assertEqual((a["charName"], a["chars"]["perf"]["name"]), ("Perf2", "Perf2"))
        self.farm.report({"account": "901", "event": "heartbeat", "level": 22, "charName": "Speed1"}, decide=lambda aid: {})
        self.assertNotEqual(a["level"], 22)                              # the old 기량 still on the field brings no level back
        b = self.acct("car0@m.com", 900, charName="Old", needCreate=False, chars={"perf": {"name": "Old", "class": None}})
        self.data["cars"][0]["force"] = {"id": "f0", "to": "NEWBIE", "at": iso(self.now - 11 * 60_000)}
        self.sync.run_once()                                             # an old command (a hub that starts later): not run
        self.assertEqual(b["charName"], "Old")
        self.assertEqual(fl.f["v1force"]["car0@m.com"]["err"], "old")

    def test_an_empty_account_makes_its_skill_new(self):
        """At character select with no command, the worker says the account has no character at all (count 0). Once it stayed so
        for 20 s, the 기량 the hub remembers are gone (deleted by hand) and the current one is made new."""
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        self.farm._now = lambda: t[0]
        a = self.acct("car1@m.com", 901, state="ON", charName="Speed1", needCreate=False, skill="speed",
                      chars={"speed": {"name": "Speed1", "class": "궁수"}}, **{"class": "궁수"})
        self.goal(WEEK("speed"))
        zero = {"account": "901", "event": "char_missing", "charName": None, "count": 0}
        self.farm.report(dict(zero), decide=lambda aid: {})
        self.assertEqual(a["charName"], "Speed1")                        # once is not enough (a list still loading reads 0)
        t[0] += 30_000
        self.farm.report(dict(zero), decide=lambda aid: {})
        self.assertEqual((a["charName"], a["chars"], a["needCreate"]), (None, {}, True))
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], "class" in cmd), (True, False))      # none known yet: the worker takes the first one, no job given
        b = self.acct("car0@m.com", 900, state="ON", charName="Speed0", needCreate=False, chars={"speed": {"name": "Speed0", "class": None}})
        self.farm.report({"account": "900", "event": "char_missing", "charName": None, "count": 0}, decide=lambda aid: {})
        self.farm.report({"account": "900", "event": "heartbeat", "level": 5, "charName": "Speed0"}, decide=lambda aid: {})
        t[0] += 30_000
        self.farm.report({"account": "900", "event": "char_missing", "charName": None, "count": 0}, decide=lambda aid: {})
        self.assertEqual(b["charName"], "Speed0")                        # a character was seen in between: kept

    def test_a_racer_that_cannot_start_waits_and_says_why(self):
        """V1 mode: when the hub cannot start the 기량 (no job to make one with), the game is not closed (the agent would start it
        again at once, open / close for ever): it waits at character select, and the reason is in 현황 and the log line."""
        self.sync.run_once()
        fl = self.fl
        a = self.acct("car1@m.com", 901, stage="LOGIN")
        self.farm._choose_class = lambda: None                         # (V1 mode always has 씨프: a job that cannot be had, simulated)
        cmd = fl._decide("901", 1)
        self.assertEqual((cmd["action"], cmd["reason"]), ("idle", "no_task"))
        self.assertNotIn("_why", cmd)
        self.assertEqual(a["state"], "NEW")
        self.assertIn("기량 시작 못 함", fl._last_cmd["901"]["why"])
        self.assertIn("허브: 기량 시작 못 함", fl._entry_step(a, self.now))
        line = fl.status_line(self.now)
        self.assertIn('"idle:no_task": 1', line)
        self.assertIn("1-1-B 기량 시작 못 함", line)

    def test_status_line_is_news_only_when_more_than_its_clocks_moved(self):
        from fleet import status_sig
        line = lambda talk, v1, games: ('status: {"agent": {"on": [], "read": null, "talk": %d}, "blocks": 9, "games": %s, '
                                        '"goals": 3, "v1": "ok", "v1Answer": %d}' % (talk, games, v1))
        self.assertEqual(status_sig(line(14520, 0, "{}")), status_sig(line(14580, 1, "{}")))    # agent gone for hours: one minute later
        self.assertEqual(status_sig(line(5, 1, "{}")), status_sig(line(65, 0, "{}")))           # agent here: still here
        self.assertNotEqual(status_sig(line(65, 1, "{}")), status_sig(line(125, 1, "{}")))      # the agent went quiet
        self.assertNotEqual(status_sig(line(5, 1, "{}")), status_sig(line(5, 130, "{}")))        # V1 stopped answering
        self.assertNotEqual(status_sig(line(5, 1, "{}")), status_sig(line(5, 1, '{"level": 2}')))  # what the games were told

    def test_no_stage_from_v1_means_no_decision(self):
        self.sync.run_once()
        self.acct("car1@m.com", 901)
        self.data["cars"][1].pop("goal")
        self.sync.run_once()
        self.assertEqual(self.fl._decide("901", 1), {"action": "idle", "reason": "no_v1"})

    def test_v1_gets_its_own_skill_name_and_the_mission_count(self):
        import mirror
        self.sync.run_once()
        a = self.acct("car1@m.com", 901)
        self.goal(WEEK("safety"))
        self.fl._decide("901", 1)
        row = mirror.row_for(self.farm.s, "901", {"stage": "FIELD", "level": 3}, login="car1@m.com", pc=1)
        self.assertEqual(mirror.level_to({"levelTo": {"default": "perf", "run2": "speed"}}, row), "safety")


class Recheck(Stage):
    """2026-12-10 재점검: what the review found."""

    def test_hello_of_the_previous_skill_is_not_the_next_skills_level(self):
        """The game says hello every minute with the level of the character on screen. Right after V1 moved the CAR from 기량 2
        (22) to 기량 3, the game is still on 기량 2's character for a few seconds: its 22 went to V1 as 기량 3 = 22 (V1 only goes
        up), and with no 임무 numbers 기량 3 counted as done at once."""
        import mirror
        self.sync.run_once()
        fl = self.fl
        a = self.acct("car1@m.com", 901, state="ON", charName="Speed1", needCreate=False, skill="speed", level=22,
                      chars={"perf": {"name": "Perf1", "class": "전사"}, "speed": {"name": "Speed1", "class": "궁수"}})
        self.goal(WEEK("speed"))
        fl._decide("901", 1)
        self.goal(WEEK("safety"))
        fl.report({"pc": 1, "account": 901, "event": "heartbeat", "stage": "FIELD", "level": 22, "charName": "Speed1"})
        self.assertEqual((a["skill"], a["charName"], a["level"]), ("safety", None, None))
        fl.hello({"pc": 1, "current": 901, "stage": "FIELD", "level": 22, "charName": "Speed1"})
        self.assertIsNone(a["level"])
        row = mirror.row_for(self.farm.s, "901", {"current": 901, "stage": "FIELD", "level": 22}, login="car1@m.com", pc=1)
        self.assertIsNone(row["level"])                                  # nothing goes to V1 for 기량 3 yet
        # its own new character: its level counts, from a hello too
        self.farm.report({"account": "901", "event": "char_created", "charName": "Safe1"}, decide=lambda aid: {})
        fl.hello({"pc": 1, "current": 901, "stage": "FIELD", "level": 4, "charName": "Safe1"})
        self.assertEqual(a["level"], 4)
        # back on 기량 1 (a known character): the 기량 3 character's level does not count for it either
        self.goal(WEEK("perf"))
        fl._decide("901", 1)
        fl.hello({"pc": 1, "current": 901, "stage": "FIELD", "level": 30, "charName": "Safe1"})
        self.assertNotEqual(a["level"], 30)

    def test_a_name_with_other_capitals_is_the_same_character(self):
        """The Lua compares names without case; the hub compared them exactly, so a level of "speed1" for "Speed1" never counted."""
        self.sync.run_once()
        a = self.acct("car1@m.com", 901, state="ON", charName="Speed1", needCreate=False, skill="speed")
        self.goal(WEEK("speed"))
        self.fl._decide("901", 1)
        self.fl.report({"pc": 1, "account": 901, "event": "heartbeat", "stage": "FIELD", "level": 9, "charName": "speed1"})
        self.assertEqual(a["level"], 9)

    def test_results_only_push_hands_out_nothing(self):
        """The agent sends what it pressed ({"ask", "launchDone"}) and does not read the answer. Launches handed out in that answer
        were counted as given but never pressed: the RACER waited LAUNCH_RETRY_MS (2 min). Now they come with the next look."""
        import fleet as F
        self.sync.run_once()
        fl, t = self.fl, [self.now + 2 * F.SPREAD_MAX_MS]
        fl._now = lambda: t[0]
        fl._boot = 0
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": []})
        fl.f["issued"].clear()
        out = fl.web_sync({"ask": True, "launchDone": [{"login": "car0@m.com", "ok": True}]})
        self.assertEqual((out["launch"], out["proxy"]), ([], []))
        self.assertTrue(fl.f["roster"]["car0@m.com"]["webRes"]["ok"])    # the result itself is taken
        self.assertIn("car1@m.com", [x["login"] for x in fl.web_sync({"ask": True})["launch"]])

    def test_spare_has_a_seat_when_its_entry_cars_have_no_block(self):
        """All 3 CARs of an ENTRY FINISH (or READY with no time left): V1's blocks that day are its SPARE CAR's only. The hub found
        the ENTRY's seat only through its 3 CARs' blocks, so the SPARE had none and was told to close. V1's ENTRY list says it."""
        n = self.now
        self.data["entries"][1]["spare"] = "car6@m.com"
        self.data["schedule"] = {"blocks": [{"entry": "E2", "car": "car6@m.com", "letter": "S", "start": n - H, "end": n + H}]}
        self.sync.run_once()
        fl = self.fl
        self.assertEqual(fl._plan_slot("car6@m.com", n), fl.f["slots"]["1-2"])
        slot, idx, win = fl._scheduled("car6@m.com")
        self.assertEqual((slot, win and win["login"]), (fl.f["slots"]["1-2"], "car6@m.com"))
        self.acct("car6@m.com", 906)
        self.assertEqual(fl._decide("906", 1)["action"], "level")


class Leveling(Stage):
    """형 (2026-12-12, V1 H1 #27): no stages any more. Every CAR keeps leveling ONE character, no target, in 3 shifts."""
    LV = staticmethod(lambda skill="perf": {"stage": "LEVELING", "skill": skill, "level": None, "missions": 0})

    def test_new_car_makes_one_character_and_keeps_leveling(self):
        self.sync.run_once()
        a = self.acct("car1@m.com", 901)
        self.goal(self.LV())
        cmd = self.fl._decide("901", 1)
        self.assertEqual((a["state"], cmd["action"], cmd["needCreate"], cmd["target"], cmd["quests"]), ("ON", "level", True, None, []))
        self.farm.report({"account": "901", "event": "char_created", "charName": "One1"}, decide=lambda aid: {})
        self.farm.report({"account": "901", "event": "heartbeat", "level": 80, "charName": "One1"}, decide=lambda aid: {})
        cmd = self.fl._decide("901", 1)
        self.assertEqual((a["state"], cmd["action"], cmd["needCreate"], cmd["charName"]), ("ON", "level", False, "One1"))

    def test_a_new_skill_in_part_keeps_the_same_character(self):
        self.sync.run_once()
        a = self.acct("car1@m.com", 901)
        self.goal(self.LV("perf"))
        self.fl._decide("901", 1)
        self.farm.report({"account": "901", "event": "char_created", "charName": "One1"}, decide=lambda aid: {})
        self.goal(self.LV("speed"))
        cmd = self.fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], cmd["charName"], a["skill"]), (False, "One1", "speed"))
        self.assertEqual(a["chars"].get("speed", {}).get("name"), "One1")

    def test_an_old_race_car_keeps_its_character_on_screen(self):
        self.sync.run_once()
        a = self.acct("car1@m.com", 901, state="ON", skill="safety", charName="Safe1", needCreate=False,
                      chars={"perf": {"name": "Perf1", "class": "궁수"}, "safety": {"name": "Safe1", "class": "전사"}})
        self.goal(self.LV("perf"))
        cmd = self.fl._decide("901", 1)
        self.assertEqual((cmd["action"], cmd["needCreate"], cmd["charName"], "class" in cmd), ("level", False, "Safe1", False))

    def test_no_character_on_screen_takes_a_made_one(self):
        self.sync.run_once()
        a = self.acct("car1@m.com", 901, charName=None, needCreate=True, chars={"speed": {"name": "Speed1", "class": "씨프"}})
        self.goal(self.LV("perf"))
        cmd = self.fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], cmd["charName"]), (False, "Speed1"))


class BankCards(T):
    """형 (2026-12-12): the cards are made on the Violet site from the account bank; their masked e-mails all look alike
    (KI***@yahoo.com), so going down the list each card becomes the next V1 RACER code with that CAR's e-mail + password.
    Only after every name, the ENTRY's COMPONENTS. Updates only, never a create."""

    def hello(self, profiles, proxies):
        return self.fl.hello({"pc": 1, "ctl": 11, "role": "tower", "profiles": profiles, "proxies": proxies})

    def run_ops(self, t, cards, rounds=40, first=()):
        fl, ops = self.fl, []
        for k in range(rounds):
            got = list(first) if k == 0 else fl._ops(1, ctl=True)
            for o in got:
                if o["op"] != "update":
                    continue
                ops.append(o)
                c = next(c for c in cards if c["id"] == o["profile"])
                c.update({"name": o["name"]} if "name" in o else {})
                c.update({"proxyId": o["proxyId"]} if "proxyId" in o else {})
                fl.report({"pc": 1, "event": "op_result", "op": "update", "id": o["id"], "profile": o["profile"], "ok": True})
            self.hello(cards, self.proxies)
            t[0] += 31_000
        return ops

    def test_cards_named_in_order_with_their_car_then_components(self):
        self.data["entries"][1]["spare"] = "car6@m.com"
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        cards = [{"id": 100 + i, "name": "KI***@yahoo.com", "game": "classic", "running": False} for i in range(8)]
        cards.insert(2, {"id": 99, "name": "my tower", "game": "classic", "running": False})       # not a bank card: left alone
        self.proxies = [{"id": 1, "name": "a", "ip": "10.0.0.0", "port": 80}, {"id": 2, "name": "b", "ip": "10.0.0.1", "port": 80}]
        first = self.hello(cards, self.proxies).get("ops") or []
        ops = self.run_ops(t, cards, first=first)
        self.assertFalse([o for o in fl._ops(1, ctl=True) if o["op"] in ("create", "proxy")])
        names = [o for o in ops if "name" in o]
        self.assertEqual([(o["profile"], o["name"], o["email"]) for o in names],
                         [(100, "1-1-A", "car0@m.com"), (101, "1-1-B", "car1@m.com"), (102, "1-1-C", "car2@m.com"),
                          (103, "1-2-A", "car3@m.com"), (104, "1-2-B", "car4@m.com"), (105, "1-2-C", "car5@m.com"),
                          (106, "1-2-S", "car6@m.com")])
        self.assertEqual(names[0]["password"], "PW0")
        first_px = next(k for k, o in enumerate(ops) if "proxyId" in o)
        self.assertTrue(all("name" in o for o in ops[:first_px]))           # every name before any COMPONENTS
        px = {o["profile"]: o["proxyId"] for o in ops if "proxyId" in o}
        self.assertEqual(px, {100: 1, 101: 1, 102: 1, 103: 2, 104: 2, 105: 2, 106: 2})
        self.assertEqual(fl.f["roster"]["car4@m.com"]["profileId"], 104)
        self.assertEqual(fl._card_name("car4@m.com"), "1-2-B")
        self.assertEqual(next(c for c in cards if c["id"] == 99)["name"], "my tower")
        self.assertEqual(next(c for c in cards if c["id"] == 107)["name"], "KI***@yahoo.com")   # one card left over
        v = fl.f["v1cards"]
        self.assertEqual((v["cars"], v["named"], v["free"]), (7, 7, 1))

    def test_password_only_to_a_trusted_tower(self):
        self.sync.run_once()
        fl, t = self.fl, [self.now]
        fl._now = lambda: t[0]
        cards = [{"id": 100, "name": "KI***@yahoo.com", "game": "classic", "running": False}]
        self.proxies = []
        fl.hello({"pc": 1, "ctl": 11, "role": "tower", "profiles": cards, "proxies": []}, trusted=False)
        t[0] += 2000
        self.assertFalse([o for o in fl._ops(1, trusted=False, ctl=True) if o["op"] == "update"])
        self.assertEqual([o["name"] for o in fl._ops(1, ctl=True) if o["op"] == "update"], ["1-1-A"])


class Thief(Stage):
    """형 (2026-12-12): every RACER is a 씨프; no job is given at random."""

    def test_new_racer_is_a_thief_and_an_unmade_one_becomes_one(self):
        self.sync.run_once()
        a = self.acct("car1@m.com", 901)
        self.goal(Leveling.LV())
        cmd = self.fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], "class" in cmd, "profile" in cmd, "newName" in cmd), (True, False, False, False))
        b = self.acct("car0@m.com", 900, needCreate=True, charName=None, **{"class": "전사"})
        b["run"] = {"n": 3, "class": "전사", "main": True, "startedAt": 0, "target": None, "quests": []}
        self.fl.farm._fix_class(b)
        self.assertEqual((b["class"], b["run"]["class"]), ("씨프", "씨프"))
        c = self.acct("car2@m.com", 902, needCreate=False, charName="War1", **{"class": "전사"})
        self.fl.farm._fix_class(c)
        self.assertEqual(c["class"], "전사")                     # a made character keeps its job

class NoCreate(Leveling):
    def test_worker_finds_its_character_and_the_hub_learns_it(self):
        """형 (2026-12-12): no creation. A CAR the hub has no name for: the worker takes the first character, the hub adopts it."""
        self.sync.run_once()
        a = self.acct("car1@m.com", 901)
        self.goal(Leveling.LV())
        self.assertTrue(self.fl._decide("901", 1)["needCreate"])
        self.fl.report({"pc": 1, "account": 901, "event": "heartbeat", "stage": "FIELD", "level": 7, "charName": "Thiefy"})
        self.assertEqual((a["charName"], a["needCreate"], a["level"]), ("Thiefy", False, 7))
        cmd = self.fl._decide("901", 1)
        self.assertEqual((cmd["needCreate"], cmd["charName"]), (False, "Thiefy"))


if __name__ == "__main__":
    unittest.main()
