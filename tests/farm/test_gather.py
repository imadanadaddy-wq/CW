"""집결 (gather): every worker game goes to one channel + map. Run: python3 tests/farm/test_gather.py"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from farm import FarmStore
import fleet
from fleet import Fleet, DAY, spread_ms, GATHER_SPREAD_MS

MAP, CH = 103000000 + 7, 38          # any positive number: the server never knows what a map id means


class Clock:
    def __init__(self, t=1_700_000_000_000):
        self.t = t
    def __call__(self):
        return self.t


def make(sessions=2, accounts=6, path=None):
    clock = Clock()
    farm = FarmStore(path, clock=clock)
    fl = Fleet(farm)
    fl.set_pc({"pc": 1, "sessions": sessions})
    fl.import_roster({"accounts": [{"id": f"user{i}@mail.com"} for i in range(accounts)]})
    return farm, fl, clock


def settle(fl, clock, left=60 * 60_000):
    """Walk the clock until every seat has a scheduled account whose block started a while ago and still lasts."""
    for _ in range(3000):
        curs = [fl._locate(s, clock.t)["cur"] for s in fl._pc_slots(1)]
        if all(c and clock.t - c["start"] > 3 * 60_000 and c["end"] - clock.t > left for c in curs):
            return curs
        clock.t += 60_000
    raise AssertionError("no block found")


class Rig:
    """One PC, `sessions` seats, the scheduled account of every seat playing a character in the field."""
    def __init__(self, sessions=2, path=None):
        n = sessions * 3
        self.farm, self.fl, self.clock = make(sessions, n, path)
        self.profs = [{"id": 100 + i, "name": f"user{i}@mail.com", "running": False} for i in range(n)]
        self.fl.hello({"pc": 1, "current": 999, "profiles": self.profs, "proxies": [], "classes": ["Hero"], "stage": "LOGIN", "ctl": 4})
        self.curs = settle(self.fl, self.clock)
        self.pids = []
        for slot, cur in zip(self.fl._pc_slots(1), self.curs):
            login = slot["members"][cur["idx"]]
            self.pids.append(next(p["id"] for p in self.profs if p["name"] == login))
        for pid in self.pids:
            self.start(pid)

    def login(self, pid):
        return next(p["name"] for p in self.profs if p["id"] == pid)

    def start(self, pid, fl=None):
        fl = fl or self.fl
        fl.hello({"pc": 1, "current": pid, "profiles": self.profs, "proxies": [], "classes": ["Hero"], "stage": "LOGIN", "ctl": 4})
        fl.report({"pc": 1, "event": "char_created", "account": pid, "charName": f"C{pid}", "class": "Hero", "ctl": 4})

    def hb(self, pid, ch=1, map_id=100000000, fl=None, **kw):
        body = {"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD", "level": 3, "charName": f"C{pid}", "ctl": 4,
                "ch": ch, "map": map_id, **kw}
        return (fl or self.fl).report({k: v for k, v in body.items() if v is not None})["cmd"]

    def go(self, **kw):
        r = self.fl.gather_set({"action": "start", "channel": CH, "map": MAP, **kw})
        self.clock.t += GATHER_SPREAD_MS            # past every worker's own delay
        return r

    def view(self, fl=None):
        return (fl or self.fl).public_state("main")["gather"]


class Validation(unittest.TestCase):
    def test_channel_and_map_must_be_sane_whole_numbers(self):
        farm, fl, _ = make()
        for ch in (0, -1, 201, 1.5, "abc", None, True, "38a", [38]):
            self.assertEqual(fl.gather_set({"action": "start", "channel": ch, "map": MAP}), {"error": "bad channel"}, ch)
        for mp in (0, -5, 1.5, "", None, True, "니오라호텔", 10 ** 10, {"id": 1}):
            self.assertEqual(fl.gather_set({"action": "start", "channel": CH, "map": mp}), {"error": "bad map"}, mp)
        self.assertFalse(fl.f["gather"]["on"])
        self.assertEqual((fl.f["gather"]["channel"], fl.f["gather"]["map"]), (38, None))      # default channel 38, no map guessed
        self.assertEqual(fl.gather_set({"action": "nope"}), {"error": "unknown action"})
        r = fl.gather_set({"action": "start", "channel": "38", "map": str(MAP), "label": "커닝시티\n니오라호텔" + "x" * 100})
        self.assertTrue(r["ok"])
        g = fl.f["gather"]
        self.assertEqual((g["on"], g["channel"], g["map"]), (True, 38, MAP))
        self.assertEqual(len(g["label"]), 60)
        self.assertNotIn("\n", g["label"])

    def test_one_target_at_a_time_and_release_keeps_the_form_values(self):
        farm, fl, clock = make()
        fl.gather_set({"action": "start", "channel": 5, "map": 111})
        t1 = fl.f["gather"]["t"]
        clock.t += 1000
        fl.gather_set({"action": "start", "channel": 6, "map": 222})
        g = fl.f["gather"]
        self.assertEqual((g["channel"], g["map"], g["on"]), (6, 222, True))                     # the new target replaced the old one
        self.assertNotEqual(g["t"], t1)
        fl.gather_set({"action": "release"})
        self.assertEqual((g["on"], g["channel"], g["map"]), (False, 6, 222))
        msgs = [x["msg"] for x in fl.f["audit"]]
        self.assertTrue(any("집결 시작: 채널 6 · 맵 222" in m for m in msgs) and msgs[-1] == "집결 해제")

    def test_not_started_during_a_halt(self):
        farm, fl, _ = make()
        fl.halt_set({"action": "halt"})
        self.assertEqual(fl.gather_set({"action": "start", "channel": CH, "map": MAP}), {"error": "halt"})
        self.assertFalse(fl.f["gather"]["on"])


class Commands(unittest.TestCase):
    def test_gather_replaces_level_and_rest_in_the_field(self):
        r = Rig()
        a, b = r.pids
        self.assertEqual(r.hb(a)["action"], "level")
        r.go()
        cmd = r.hb(a)
        self.assertEqual(cmd, {"action": "gather", "channel": CH, "map": MAP, "id": r.fl.f["gather"]["t"]})
        # the other one reaches its target level: it would rest now, and gathers instead
        r.farm.s["settings"]["targetLevel"] = 3
        r.hb(b)
        r.farm.s["settings"]["targetLevel"] = 15
        self.assertEqual(r.farm.s["accounts"][str(b)]["state"], "WAIT")
        r.farm.s["accounts"][str(b)].update(charName=f"C{b}")
        self.assertEqual(r.hb(b)["action"], "gather")
        self.assertEqual(r.farm.s["accounts"][str(b)]["activity"], "resting")             # its normal state goes on underneath
        r.fl.gather_set({"action": "release"})
        self.assertEqual(r.hb(a)["action"], "level")                                      # back to normal on the next heartbeat
        self.assertEqual(r.hb(b)["action"], "rest")

    def test_each_worker_starts_after_its_own_fixed_delay(self):
        r = Rig(sessions=3)
        r.fl.gather_set({"action": "start", "channel": CH, "map": MAP})
        t0 = r.fl.f["gather"]["t"]
        delays = {pid: spread_ms(r.fl.f["seed"], r.login(pid), t0, 0, GATHER_SPREAD_MS) for pid in r.pids}
        self.assertTrue(all(0 <= d <= GATHER_SPREAD_MS for d in delays.values()))
        self.assertEqual(len(set(delays.values())), 3)                                      # not all in the same second
        for pid, d in delays.items():
            r.clock.t = t0 + d - 1
            self.assertEqual(r.hb(pid)["action"], "level")
            self.assertEqual(r.fl._gst[str(pid)]["why"], "turn")
            r.clock.t = t0 + d
            self.assertEqual(r.hb(pid)["action"], "gather")
        fl2 = Fleet(r.farm)                                                                 # same delays after a restart
        self.assertEqual({pid: spread_ms(fl2.f["seed"], r.login(pid), fl2.f["gather"]["t"], 0, GATHER_SPREAD_MS) for pid in r.pids}, delays)

    def test_halt_and_finish_keep_precedence(self):
        r = Rig()
        a, b = r.pids
        r.go()
        self.assertEqual(r.hb(a)["action"], "gather")
        # off shift: the block ends -> closing delay, then finish; never gather
        cur = r.curs[0]
        delay = spread_ms(r.fl.f["seed"], r.login(a), cur["end"] // DAY)
        r.clock.t = cur["end"] + delay - 500
        self.assertEqual(r.hb(a, CH, MAP), {"action": "idle", "reason": "closing"})
        r.clock.t = cur["end"] + delay
        self.assertEqual(r.hb(a, CH, MAP), {"action": "finish", "mode": "terminate", "reason": "off_shift"})
        self.assertNotIn(str(a), r.fl._gst)                                                 # and it no longer counts as gathering
        # a game whose account has no seat (the tower's profile, a stray client) is told to finish, never to gather
        r.fl.hello({"pc": 1, "current": 100 + 99, "profiles": r.profs + [{"id": 199, "name": "tower", "running": True}], "proxies": [], "classes": ["Hero"], "stage": "FIELD", "ctl": 3})
        got = r.fl.report({"pc": 1, "event": "heartbeat", "account": 199, "stage": "FIELD", "ctl": 3, "ch": 1, "map": 5})["cmd"]
        self.assertNotEqual(got.get("action"), "gather")
        # halt: every client closes at once, gather or not
        r.fl.halt_set({"action": "halt"})
        for pid in (a, b):
            self.assertEqual(r.hb(pid), {"action": "finish", "mode": "terminate", "reason": "halt"})
        self.assertEqual(r.view()["total"], 0)

    def test_disabled_or_banned_account_is_not_gathered(self):
        r = Rig()
        a, _ = r.pids
        r.go()
        self.assertEqual(r.hb(a)["action"], "gather")
        r.farm.account_action({"id": str(a), "action": "disable"})
        self.assertNotEqual(r.hb(a)["action"], "gather")

    def test_only_a_worker_standing_in_the_field_on_its_character(self):
        r = Rig()
        a, b = r.pids
        r.go()
        self.assertEqual(r.fl.report({"pc": 1, "event": "heartbeat", "account": a, "stage": "LOGIN", "ctl": 4})["cmd"]["action"], "level")
        self.assertEqual(r.fl._gst[str(a)], {"t": r.clock.t, "st": "wait", "why": "not_field"})
        self.assertEqual(r.hb(a, charName="Other")["action"], "level")                    # first the right character
        self.assertEqual(r.fl._gst[str(a)]["why"], "character")
        r.farm.s["accounts"][str(b)].update(needCreate=True)
        self.assertEqual(r.hb(b)["action"], "level")                                      # a character has to be made first
        r.farm.s["accounts"][str(b)].update(needCreate=False)
        self.assertEqual(r.hb(a)["action"], "gather")
        self.assertEqual(r.hb(b)["action"], "gather")
        # between two channels / maps the game reports LOADING: the command stays (the worker waits), login does not keep it
        load = {"pc": 1, "event": "heartbeat", "account": a, "stage": "LOADING", "ctl": 3}
        self.assertEqual(r.fl.report(load)["cmd"]["action"], "gather")
        self.assertEqual(r.fl.report({**load, "stage": "LOGIN"})["cmd"]["action"], "level")

    def test_old_controller_keeps_its_normal_command(self):
        r = Rig()
        a, _ = r.pids
        r.go()
        self.assertEqual(r.hb(a, ctl=2)["action"], "level")
        self.assertEqual(r.hb(a, ctl=None)["action"], "level")
        row = next(w for w in r.view()["workers"] if w["login"] == r.login(a))
        self.assertEqual(row["st"], "old")

    def test_other_reports_and_hello_keep_the_gather_command(self):
        r = Rig()
        a, _ = r.pids
        r.go()
        self.assertEqual(r.hb(a)["action"], "gather")
        got = r.fl.report({"pc": 1, "event": "profile_set", "account": a, "profile": "Hero", "ctl": 3})["cmd"]
        self.assertEqual(got["action"], "gather")
        got = r.fl.hello({"pc": 1, "current": a, "profiles": r.profs, "proxies": [], "classes": ["Hero"], "stage": "FIELD", "ctl": 3,
                          "charName": f"C{a}", "ch": 1, "map": 100000000})["cmd"]
        self.assertEqual(got["action"], "gather")


class Arrival(unittest.TestCase):
    def test_arrived_counting_and_per_worker_status(self):
        r = Rig(sessions=3)
        a, b, c = r.pids
        r.go(label="니오라호텔")
        gid = r.fl.f["gather"]["t"]
        for pid in r.pids:
            r.hb(pid)
        v = r.view()
        self.assertEqual((v["on"], v["channel"], v["map"], v["label"], v["arrived"], v["total"]), (True, CH, MAP, "니오라호텔", 0, 3))
        self.assertEqual({w["st"] for w in v["workers"]}, {"sent"})
        r.hb(a, 1, 100000000, gather={"id": gid, "st": "channel", "why": "rejected"})
        r.hb(b, CH, 100000000, gather={"id": gid, "st": "moving"})
        r.hb(c, CH, MAP, gather={"id": gid, "st": "arrived"}, mapName="Kerning City")
        v = r.view()
        rows = {w["login"]: w for w in v["workers"]}
        self.assertEqual((v["arrived"], v["total"]), (1, 3))
        self.assertEqual((rows[r.login(a)]["st"], rows[r.login(a)]["why"]), ("channel", "rejected"))
        self.assertEqual(rows[r.login(b)]["st"], "moving")
        self.assertEqual((rows[r.login(c)]["st"], rows[r.login(c)]["ch"], rows[r.login(c)]["map"], rows[r.login(c)]["mapName"], rows[r.login(c)]["char"]),
                         ("arrived", CH, MAP, "Kerning City", f"C{c}"))
        # right channel, wrong map (or the other way round) is not arrived, whatever the worker claims
        r.hb(b, CH + 1, MAP, gather={"id": gid, "st": "arrived"})
        self.assertEqual(r.view()["arrived"], 1)
        # a failure and its reason reach the dashboard; text that is not a plain reason code is cut down
        r.hb(a, 1, 100000000, gather={"id": gid, "st": "failed", "why": "no_route"})
        r.hb(b, CH, 5, gather={"id": gid, "st": "failed", "why": "<script>alert(1)</script>"})
        rows = {w["login"]: w for w in r.view()["workers"]}
        self.assertEqual((rows[r.login(a)]["st"], rows[r.login(a)]["why"]), ("failed", "no_route"))
        self.assertEqual(rows[r.login(b)]["why"], "scriptalertscript")
        # a status that belongs to an earlier gather is ignored
        r.hb(a, 1, 100000000, gather={"id": gid - 5, "st": "moving"})
        self.assertEqual({w["login"]: w for w in r.view()["workers"]}[r.login(a)]["st"], "failed")
        # everybody there
        for pid in r.pids:
            r.hb(pid, CH, MAP)
        v = r.view()
        self.assertEqual((v["arrived"], v["total"]), (3, 3))
        # a worker that stops reporting drops out of the count
        r.clock.t += fleet.ALIVE_MS + 1
        r.hb(a, CH, MAP)
        v = r.view()
        self.assertEqual((v["arrived"], v["total"], v["n"]), (1, 1, 1))

    def test_where_table_without_gather(self):
        r = Rig()
        a, b = r.pids
        r.hb(a, 7, 104000000, mapName="Lith Harbor")
        r.hb(b, 12, 103000000)
        v = r.view()
        self.assertEqual((v["on"], v["total"], v["n"]), (False, 0, 2))
        rows = {w["login"]: w for w in v["workers"]}
        self.assertEqual((rows[r.login(a)]["ch"], rows[r.login(a)]["map"], rows[r.login(a)]["mapName"], rows[r.login(a)]["st"]), (7, 104000000, "Lith Harbor", None))
        self.assertEqual((rows[r.login(b)]["mapName"], rows[r.login(b)]["seat"]), (None, "1-2"))
        # a game that left the field has no position; junk values are not kept
        r.fl.report({"pc": 1, "event": "heartbeat", "account": a, "stage": "LOGIN", "ctl": 4})
        r.hb(b, "x", {"a": 1})
        self.assertEqual(r.view()["n"], 0)
        # an account the server does not know (the tower's own profile) is never listed
        r.fl.report({"pc": 1, "event": "heartbeat", "account": 777, "stage": "FIELD", "ctl": 3, "ch": 1, "map": 5})
        self.assertEqual(r.view()["n"], 0)

    def test_position_and_status_are_not_written_to_the_state_file(self):
        r = Rig()
        a, _ = r.pids
        r.go()
        r.hb(a, CH, MAP, mapName="Kerning City")
        blob = json.dumps(r.farm.s, ensure_ascii=False)
        self.assertNotIn("Kerning City", blob)
        self.assertEqual(set(r.fl.f["gather"]), {"on", "follow", "channel", "map", "label", "t"})


class Persistence(unittest.TestCase):
    def test_gather_survives_a_restart(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "farm_state.json")
        r = Rig(path=path)
        a, b = r.pids
        r.go(label="호텔")
        self.assertEqual(r.hb(a)["action"], "gather")
        r.farm.flush_now()
        with open(path, encoding="utf-8") as fh:
            saved = json.load(fh)["fleet"]["gather"]
        self.assertEqual((saved["on"], saved["channel"], saved["map"], saved["label"]), (True, CH, MAP, "호텔"))
        farm2 = FarmStore(path, clock=r.clock)
        fl2 = Fleet(farm2)
        self.assertEqual(fl2.f["gather"], r.fl.f["gather"])
        self.assertEqual(r.hb(a, fl=fl2), {"action": "gather", "channel": CH, "map": MAP, "id": saved["t"]})     # same id: the worker carries on
        r.hb(b, CH, MAP, fl=fl2)
        v = r.view(fl2)
        self.assertEqual((v["on"], v["arrived"], v["total"]), (True, 1, 2))
        fl2.gather_set({"action": "release"})
        farm2.flush_now()
        fl3 = Fleet(FarmStore(path, clock=r.clock))
        self.assertFalse(fl3.f["gather"]["on"])
        self.assertEqual(r.hb(a, fl=fl3)["action"], "level")

    def test_state_from_before_the_feature_and_a_broken_entry_load(self):
        farm = FarmStore(None, clock=Clock())
        farm.s["fleet"] = {"seed": "abc"}
        self.assertEqual(Fleet(farm).f["gather"], {"on": False, "follow": False, "channel": 38, "map": None, "label": "", "t": None})
        farm.s["fleet"]["gather"] = "junk"
        self.assertEqual(Fleet(farm).f["gather"]["on"], False)

    def test_export_and_undo_do_not_carry_the_gather_target(self):
        """Like the other run switches (halt, auto refill): the layout export and the undo snapshot hold accounts / proxies / groups only."""
        r = Rig()
        r.go()
        self.assertNotIn("gather", r.fl.export_layout())
        r.fl._snapshot("x")
        self.assertNotIn("gather", r.fl.f["undo"]["data"])
        r.fl.undo()
        self.assertTrue(r.fl.f["gather"]["on"])                                              # an undo of a roster change does not switch it off


class TowerFollow(unittest.TestCase):
    TOWER = 1000

    def tower_hb(self, r, ch=38, map_id=MAP, **kw):
        body = {"pc": 1, "event": "heartbeat", "account": self.TOWER, "stage": "FIELD", "charName": "TowerChar", "ctl": 4, "role": "tower",
                "ch": ch, "map": map_id, "mapName": "Kerning City", **kw}
        return r.fl.report(body)

    def test_follow_without_a_tower_position_waits_and_workers_keep_their_work(self):
        r = Rig()
        a, _ = r.pids
        self.assertEqual(r.fl.gather_set({"action": "start", "follow": True})["ok"], True)
        g = r.fl.f["gather"]
        self.assertEqual((g["on"], g["follow"], g["map"]), (True, True, None))
        r.clock.t += GATHER_SPREAD_MS
        self.assertEqual(r.hb(a)["action"], "level")                                    # nothing to follow yet
        self.assertIsNone(r.view()["tower"])

    def test_follow_takes_the_tower_position_and_moves_with_it(self):
        r = Rig()
        a, _ = r.pids
        self.tower_hb(r, 38, MAP)
        r.fl.gather_set({"action": "start", "follow": True})
        g = r.fl.f["gather"]
        self.assertEqual((g["channel"], g["map"]), (38, MAP))
        r.clock.t += GATHER_SPREAD_MS
        self.assertEqual(r.hb(a), {"action": "gather", "channel": 38, "map": MAP, "id": g["t"]})
        t0 = g["t"]
        r.clock.t += 5000
        self.tower_hb(r, 5, MAP + 1)                                                    # the tower walks to another map / channel
        self.assertEqual((g["channel"], g["map"]), (5, MAP + 1))
        self.assertGreater(g["t"], t0)                                                  # a new target: spread out again
        self.assertEqual(r.hb(a)["action"], "level")                                    # first the worker's own turn (spread)
        r.clock.t += GATHER_SPREAD_MS
        self.assertEqual(r.hb(a), {"action": "gather", "channel": 5, "map": MAP + 1, "id": g["t"]})
        v = r.view()
        self.assertEqual((v["follow"], v["tower"]["ch"], v["tower"]["map"], v["tower"]["char"], v["tower"]["mapName"]), (True, 5, MAP + 1, "TowerChar", "Kerning City"))
        self.assertTrue(any("타워가 옮겨감" in x["msg"] for x in r.fl.f["audit"]))

    def test_a_fixed_target_is_not_moved_by_the_tower_and_the_tower_is_no_worker(self):
        r = Rig()
        r.go()
        before = (r.fl.f["gather"]["channel"], r.fl.f["gather"]["map"])
        self.tower_hb(r, 7, 999)
        self.assertEqual((r.fl.f["gather"]["channel"], r.fl.f["gather"]["map"]), before)
        self.assertEqual(r.fl._where.get(str(self.TOWER)), None)                         # the tower never shows up in the worker table
        self.assertEqual([w["login"] for w in r.view()["workers"] if w["char"] == "TowerChar"], [])

    def test_the_tower_position_needs_the_field_and_both_numbers(self):
        r = Rig()
        self.tower_hb(r, 38, MAP)
        self.tower_hb(r, None, None)
        self.tower_hb(r, 38, MAP + 5, stage="LOADING")
        self.assertEqual((r.fl._tower["ch"], r.fl._tower["map"]), (38, MAP))            # between two maps the last position stays
        self.assertIsNone(Rig().fl._tower)


class TradeTest(unittest.TestCase):
    TOWER = 1000

    def rig(self, same_map=True):
        r = Rig()
        a, b = r.pids
        r.fl.report({"pc": 1, "event": "heartbeat", "account": self.TOWER, "stage": "FIELD", "charName": "TowerChar", "ctl": 4, "role": "tower", "ch": 38, "map": MAP})
        r.hb(a, 38, MAP if same_map else MAP + 1)
        r.hb(b, 38, MAP)
        return r, a, b

    def start(self, r, a, **kw):
        return r.fl.tradetest_set({"action": "start", "login": r.login(a), "tab": 4, "pos": 3, "count": 2, "meso": 1, **kw})

    def test_start_needs_tower_worker_same_map_and_sane_numbers(self):
        r, a, b = self.rig(same_map=False)
        self.assertEqual(self.start(r, a), {"error": "not_same_map"})
        self.assertEqual(r.fl.tradetest_set({"action": "start", "login": "nobody"}), {"error": "no such account"})
        for key, bad in (("tab", 0), ("tab", 6), ("pos", 0), ("count", 70000), ("meso", -1), ("meso", "1.5"), ("count", True)):
            self.assertEqual(self.start(r, b, **{key: bad}), {"error": "bad " + key}, (key, bad))
        r2 = Rig()
        self.assertEqual(r2.fl.tradetest_set({"action": "start", "login": r2.login(r2.pids[0]), "tab": 4, "pos": 1, "count": 1, "meso": 0}), {"error": "tower_unknown"})
        r.fl.halt_set({"action": "halt"})
        self.assertEqual(self.start(r, b), {"error": "halt"})
        self.assertIsNone(r.fl._tt)

    def test_the_worker_gets_the_command_and_the_tower_gets_only_that_name(self):
        r, a, b = self.rig()
        self.assertEqual(self.start(r, a), {"ok": True})
        self.assertEqual(self.start(r, b), {"error": "busy"})
        tt = r.fl._tt
        self.assertEqual(r.hb(a), {"action": "tradetest", "target": "TowerChar", "tab": 4, "pos": 3, "count": 2, "meso": 1, "id": tt["t"]})
        self.assertEqual(r.hb(b)["action"], "level")                                       # nobody else is touched
        tower = r.fl.report({"pc": 1, "event": "heartbeat", "account": self.TOWER, "stage": "FIELD", "charName": "TowerChar", "ctl": 4, "role": "tower", "ch": 38, "map": MAP})
        self.assertEqual(tower["allow"], [f"C{a}"])
        worker = r.fl.report({"pc": 1, "event": "heartbeat", "account": a, "stage": "FIELD", "charName": f"C{a}", "ctl": 4, "ch": 38, "map": MAP})
        self.assertNotIn("allow", worker)                                                  # only the tower is told the list

    def test_results_are_kept_cleaned_and_the_test_ends(self):
        r, a, b = self.rig()
        self.start(r, a)
        tt = r.fl._tt
        r.hb(a, 38, MAP, tradetest={"id": tt["t"], "st": "check", "open": True, "res": {
            "request": {"ok": True}, "item": {"raised": True, "ok": False, "err": "attempt to call a nil value\nx" + "y" * 400},
            "meso": {"missing": True, "ok": False}, "evil": {"ok": True}}})
        v = r.view()["tradetest"]
        self.assertEqual((v["on"], v["st"], v["open"]), (True, "check", True))
        self.assertEqual(set(v["res"]), {"request", "item", "meso"})
        self.assertTrue(v["res"]["request"]["ok"] and v["res"]["item"]["raised"] and v["res"]["meso"]["missing"])
        self.assertLessEqual(len(v["res"]["item"]["err"]), 160)
        self.assertNotIn("\n", v["res"]["item"]["err"])
        r.hb(a, 38, MAP, tradetest={"id": tt["t"] + 1, "st": "done", "res": {}})            # another run's id: ignored
        self.assertTrue(r.view()["tradetest"]["on"])
        r.hb(a, 38, MAP, tradetest={"id": tt["t"], "st": "done", "res": {"item": {"ok": False, "err": "not allowed"}, "cancel": {"ok": True}}})
        v = r.view()["tradetest"]
        self.assertEqual((v["on"], v["st"]), (False, "done"))
        self.assertEqual(r.hb(a)["action"], "level")                                       # the worker is released
        tower = r.fl.report({"pc": 1, "event": "heartbeat", "account": self.TOWER, "stage": "FIELD", "charName": "TowerChar", "ctl": 4, "role": "tower", "ch": 38, "map": MAP})
        self.assertEqual(tower["allow"], [])

    def test_timeout_old_controller_and_stop(self):
        r, a, b = self.rig()
        self.start(r, a)
        def again():                                    # fresh positions of the tower and the worker (they report every 5 s)
            r.fl.report({"pc": 1, "event": "heartbeat", "account": self.TOWER, "stage": "FIELD", "charName": "TowerChar", "ctl": 4, "role": "tower", "ch": 38, "map": MAP})
            r.hb(a, 38, MAP)
        r.clock.t += fleet.TRADETEST_MAX_MS + 1000
        self.assertEqual(r.hb(a, 38, MAP)["action"], "level")
        self.assertEqual((r.view()["tradetest"]["on"], r.view()["tradetest"]["st"]), (False, "timeout"))
        r.clock.t += 1000
        again()
        self.assertEqual(self.start(r, a), {"ok": True})
        self.assertEqual(r.hb(a, ctl=3)["action"], "level")                                 # a controller that does not know the action keeps working
        self.assertEqual(r.view()["tradetest"]["st"], "old")
        r.clock.t += 1000
        again()
        self.assertEqual(self.start(r, a), {"ok": True})
        r.fl.tradetest_set({"action": "stop"})
        self.assertEqual((r.view()["tradetest"]["on"], r.view()["tradetest"]["st"]), (False, "stopped"))
        self.assertEqual(r.fl.tradetest_set({"action": "x"}), {"error": "unknown action"})

    def test_the_test_is_never_written_to_the_state_file(self):
        r, a, b = self.rig()
        self.start(r, a)
        saved = {k: v for k, v in r.fl.f.items() if k != "audit"}                           # the audit line names the account and the character
        blob = json.dumps(saved, ensure_ascii=False)
        self.assertNotIn("TowerChar", blob)
        self.assertNotIn("tradetest", blob.lower())


if __name__ == "__main__":
    unittest.main()
