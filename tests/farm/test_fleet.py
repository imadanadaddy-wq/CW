"""Fleet layer tests: python tests/farm/test_fleet.py"""
import json, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from farm import FarmStore
import fleet
from fleet import Fleet, HOUR, DAY, WEEK, week_plan, windows, locate


class Clock:
    def __init__(self, t=1_700_000_000_000):
        self.t = t
    def __call__(self):
        return self.t


def make(sessions=2, accounts=6, clock=None):
    clock = clock or Clock()
    farm = FarmStore(None, clock=clock)
    fl = Fleet(farm)
    fl.set_pc({"pc": 1, "sessions": sessions})
    fl.import_roster({"accounts": [{"id": f"user{i}@mail.com", "proxy": f"10.0.0.{i}:80", "password": "SECRET"} for i in range(accounts)]})
    return farm, fl, clock


def hello(fl, current=None, pc=1, profiles=None, proxies=None):
    return fl.hello({"pc": pc, "current": current, "profiles": profiles if profiles is not None else [
        {"id": 100 + i, "name": f"user{i}@mail.com", "running": False} for i in range(6)],
        "proxies": proxies or [], "classes": ["Hero", "Bishop"], "stage": "FIELD"})


class Maths(unittest.TestCase):
    def test_week_plan_totals(self):
        for seed in ("a:1", "b:7", "slot:123"):
            dur, gaps = week_plan(seed)
            for d in range(7):
                self.assertEqual(sum(dur[d]), DAY)
            for i in range(3):
                col = sum(dur[d][i] for d in range(7))
                self.assertLess(abs(col - 7 * DAY // 3), 5)          # exactly 56 h a week (ms rounding only)
            lo = min(min(r) for r in dur); hi = max(max(r) for r in dur)
            self.assertGreaterEqual(lo, 8 * HOUR - int(2.5 * HOUR) - 5)
            self.assertLessEqual(hi, 8 * HOUR + int(2.5 * HOUR) + 5)
            self.assertGreater(len({round(x / 60000) for r in dur for x in r}), 10)   # lengths really vary

    def test_windows_do_not_overlap_and_cover_most_of_the_day(self):
        w = sorted(windows("s", 5 * HOUR, 0, 3 * WEEK), key=lambda x: x[1])
        for (i1, s1, e1), (i2, s2, e2) in zip(w, w[1:]):
            self.assertLessEqual(e1, s2)
            self.assertEqual(i2, (i1 + 1) % 3)                      # fixed shift order A,B,C,A,B,C
        total = sum(e - s for i, s, e in windows("s", 5 * HOUR, WEEK, 2 * WEEK) if s >= WEEK and e <= 2 * WEEK)
        self.assertGreater(total / 3, 7.4 * HOUR * 7)               # ~7.5-8 h a day after the small gaps
        self.assertLessEqual(total / 3, 8 * HOUR * 7)

    def test_start_hour_stays_near_the_habit(self):
        starts = [s % DAY for i, s, e in windows("s", 0, 0, 4 * WEEK) if i == 0]
        spread = max(starts) - min(starts)
        self.assertLess(spread, 3 * HOUR)

    def test_deterministic_and_locate(self):
        a = locate("s", 3 * HOUR, 1_700_000_000_000)
        b = locate("s", 3 * HOUR, 1_700_000_000_000)
        self.assertEqual(a, b)
        self.assertTrue(a["cur"] is None or a["cur"]["start"] <= 1_700_000_000_000 < a["cur"]["end"])


class Roster(unittest.TestCase):
    def test_passwords_never_stored(self):
        farm, fl, _ = make()
        blob = json.dumps(farm.s)
        self.assertNotIn("SECRET", blob)
        self.assertEqual(fl.f["roster"]["user0@mail.com"]["proxy"], "10.0.0.0:80")

    def test_proxy_with_credentials_is_dropped(self):
        farm, fl, _ = make(accounts=0)
        fl.import_roster({"accounts": [{"id": "x", "proxy": "1.2.3.4:80:u:p"}, {"id": "y", "proxy": "1.2.3.4:80"}]})
        self.assertEqual(fl.f["roster"]["x"]["proxy"], "")
        self.assertEqual(fl.f["roster"]["y"]["proxy"], "1.2.3.4:80")

    def test_assign_three_per_slot_in_order_and_queue(self):
        farm, fl, _ = make(sessions=2, accounts=8)
        slots = fl._ordered_slots()
        self.assertEqual(slots[0]["members"], ["user0@mail.com", "user1@mail.com", "user2@mail.com"])
        self.assertEqual(slots[1]["members"], ["user3@mail.com", "user4@mail.com", "user5@mail.com"])
        st = fl.public_state()
        self.assertEqual(st["counts"]["queued"], 2)

    def test_banned_account_is_replaced_from_the_queue(self):
        farm, fl, _ = make(sessions=1, accounts=4)
        hello(fl, current=None)
        pid = fl.f["roster"]["user1@mail.com"]["profileId"]
        farm.account_action({"id": str(pid), "action": "mark_banned"})
        fl.assign()
        self.assertEqual(fl._ordered_slots()[0]["members"], ["user0@mail.com", "user3@mail.com", "user2@mail.com"])

    def test_matching_exact_and_masked(self):
        farm, fl, _ = make(accounts=0)
        fl.import_roster({"accounts": [{"id": "alpha@x.com"}, {"id": "bravo@y.org"}, {"id": "plainid"}]})
        hello(fl, profiles=[{"id": 1, "name": "alpha@x.com"}, {"id": 2, "name": "br***@y.org"}, {"id": 3, "name": "plainid"}])
        r = fl.f["roster"]
        self.assertEqual((r["alpha@x.com"]["profileId"], r["bravo@y.org"]["profileId"], r["plainid"]["profileId"]), (1, 2, 3))

    def test_ambiguous_masked_match_is_not_guessed(self):
        farm, fl, _ = make(accounts=0)
        fl.import_roster({"accounts": [{"id": "alpha@x.com"}]})
        hello(fl, profiles=[{"id": 1, "name": "al***@x.com"}, {"id": 2, "name": "al***@x.com"}])
        self.assertIsNone(fl.f["roster"]["alpha@x.com"]["profileId"])
        self.assertEqual(fl.f["roster"]["alpha@x.com"]["match"], "ambiguous")


class Decisions(unittest.TestCase):
    def setUp(self):
        self._via = fleet.LAUNCH_VIA_WEB
        fleet.LAUNCH_VIA_WEB = False                                 # these tests cover the tower's own launch ops
    def tearDown(self):
        fleet.LAUNCH_VIA_WEB = self._via

    def window_start(self, fl, slot_key, idx, clock):
        seed = fl._slot_seed(slot_key)
        slot = fl.f["slots"][slot_key]
        for i, s, e in sorted(windows(seed, slot["offset"], clock.t, clock.t + 2 * DAY), key=lambda w: w[1]):
            if i == idx and s > clock.t:
                return s, e
        raise AssertionError

    def test_ops_launch_only_the_scheduled_account_and_dedupe(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        hello(fl)
        s, e = self.window_start(fl, "1-1", 1, clock)
        clock.t = s + 60_000
        res = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD"})
        want = fl.f["roster"]["user1@mail.com"]["profileId"]
        self.assertEqual(res["ops"], [{"op": "launch", "profile": want}])
        again = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD"})
        self.assertEqual(again["ops"], [])                           # not re-issued within 2 min
        clock.t += fl.LAUNCH_RETRY_MS if hasattr(fl, "LAUNCH_RETRY_MS") else fleet.LAUNCH_RETRY_MS
        third = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD"})
        self.assertEqual(len(third["ops"]), 1)

    def test_proxy_op_uses_the_matching_violet_proxy(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        hello(fl, proxies=[{"id": 9, "name": "p", "ip": "10.0.0.1", "port": 80}])
        s, e = self.window_start(fl, "1-1", 1, clock)
        clock.t = s + 60_000
        res = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD"})
        self.assertEqual(res["ops"][0].get("proxyId"), 9)

    def test_keeper_stays_until_the_scheduled_client_is_alive_then_finishes(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        hello(fl)
        s, e = self.window_start(fl, "1-1", 1, clock)
        clock.t = s + 60_000
        # account 0 (profile 100) is online but it is account 1's time
        r = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD"})
        self.assertEqual(r["cmd"]["action"], "idle")
        self.assertEqual(r["cmd"]["reason"], "keeper")
        pid1 = str(fl.f["roster"]["user1@mail.com"]["profileId"])
        fl.report({"pc": 1, "event": "heartbeat", "account": pid1, "stage": "LOGIN"})        # account 1 is now alive
        r = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD"})
        self.assertEqual(r["cmd"]["action"], "finish")

    def test_scheduled_new_account_levels_then_waits_and_hunts_until_window_end(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        hello(fl)
        s, e = self.window_start(fl, "1-1", 0, clock)
        clock.t = s + 60_000
        r = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "LOGIN"})
        self.assertEqual(r["cmd"]["action"], "level")
        fl.report({"pc": 1, "event": "char_created", "account": "100", "charName": "Kim", "class": r["cmd"]["class"]})
        r = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD", "level": 15, "charName": "Kim"})
        self.assertEqual(farm.s["accounts"]["100"]["state"], "WAIT")
        self.assertEqual(r["cmd"]["action"], "rest")
        tail = r["cmd"]["runUntil"] - clock.t                                           # target reached: 1-2 more hours, then stop
        self.assertTrue(60 * 60_000 <= tail <= 120 * 60_000, tail)
        clock.t = e + 1000
        r = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD", "level": 15, "charName": "Kim"})
        self.assertIn(r["cmd"]["action"], ("idle", "finish"))

    def test_unseated_or_banned_accounts_are_not_launched(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        hello(fl)
        farm.account_action({"id": "101", "action": "mark_banned"})
        s, e = self.window_start(fl, "1-1", 1, clock)
        clock.t = s + 60_000
        r = fl.report({"pc": 1, "event": "heartbeat", "account": "100", "stage": "FIELD"})
        self.assertEqual(r["ops"], [])

    def test_pc_is_required(self):
        farm, fl, _ = make()
        with self.assertRaises(ValueError):                          # neither a PC number nor an account to place it by
            fl.report({"event": "heartbeat"})
        with self.assertRaises(ValueError):
            fl.report({"pc": 0, "event": "heartbeat", "account": "1"})   # a number that is given must be 1..999
        r = fl.report({"event": "heartbeat", "account": "1"})        # no number: placed by the account's seat (here: it has none)
        self.assertEqual(r["ops"], [])


class ProxyPool(unittest.TestCase):
    def test_pool_add_remove_and_set_proxy(self):
        farm, fl, _ = make()
        r = fl.set_proxy_pool({"proxies": ["9.9.9.1:8080", "9.9.9.2:81", "bad", "9.9.9.1:8080"]})
        self.assertEqual(r["total"], 2)
        self.assertIn("error", fl.roster_action({"login": "user0@mail.com", "action": "set_proxy", "proxy": "1.1.1.1:1"}))
        self.assertTrue(fl.roster_action({"login": "user0@mail.com", "action": "set_proxy", "proxy": "9.9.9.1:8080"})["ok"])
        self.assertEqual(fl.f["roster"]["user0@mail.com"]["proxy"], "9.9.9.1:8080")
        fl.set_proxy_pool({"proxies": ["9.9.9.1:8080"], "mode": "remove"})
        self.assertEqual(fl.f["proxyPool"], ["9.9.9.2:81"])
        self.assertEqual(fl.f["roster"]["user0@mail.com"]["proxy"], "")            # removed from the pool -> cleared from the account

    def test_import_without_proxy_keeps_the_chosen_one(self):
        farm, fl, _ = make()
        fl.set_proxy_pool({"proxies": ["9.9.9.1:8080"]})
        fl.roster_action({"login": "user0@mail.com", "action": "set_proxy", "proxy": "9.9.9.1:8080"})
        fl.import_roster({"accounts": [{"id": "user0@mail.com"}]})
        self.assertEqual(fl.f["roster"]["user0@mail.com"]["proxy"], "9.9.9.1:8080")

    def test_span_covers_the_day(self):
        farm, fl, _ = make()
        slot = fl.public_state()["slots"][0]
        self.assertGreater(slot["span"][-1]["end"] - slot["span"][0]["start"], 24 * HOUR)


class Groups(unittest.TestCase):
    def setup(self, accounts=9, proxies=3, sessions=3):
        farm, fl, clock = make(sessions=sessions, accounts=accounts)
        fl.set_proxy_pool({"proxies": [f"9.9.9.{i}:80" for i in range(proxies)]})
        return farm, fl

    def create(self, fl, **counts):
        return fl.group_action({"action": "create", **counts})

    def names(self, fl):
        return [f"{g['bundle']}-{g['n']}" for g in fl.f["groups"]]

    def test_create_makes_only_what_was_asked(self):
        farm, fl = self.setup(accounts=20, proxies=6, sessions=6)
        r = self.create(fl, b3=1, b1=1)
        self.assertEqual((r["ok"], r["created"], r["bundles"]), (True, 4, 2))
        self.assertEqual(self.names(fl), ["1-1", "1-2", "1-3", "2-1"])            # "<bundle>-<session>"
        self.assertEqual(len(fl._free_accounts()), 20 - 12)                        # the rest stays where it was
        self.assertEqual(len(fl._free_proxies()), 2)
        self.assertEqual(self.create(fl, b1=2)["created"], 2)
        self.assertEqual(self.names(fl)[-2:], ["3-1", "4-1"])
        g = fl.f["groups"][0]
        self.assertTrue(all(fl.f["roster"][x]["proxy"] == g["proxy"] for x in g["accounts"]))   # the proxy follows the group
        self.assertIn("error", fl.roster_action({"login": g["accounts"][0], "action": "set_proxy", "proxy": "9.9.9.5:80"}))

    def test_create_is_blocked_and_says_how_much_is_missing(self):
        farm, fl = self.setup(accounts=10, proxies=2)
        r = self.create(fl, b10=1, b3=1, b1=2)                                      # 15 sessions: 45 accounts, 15 proxies
        self.assertFalse(r.get("ok"))
        self.assertEqual(r["need"], {"sessions": 15, "accounts": 45, "proxies": 15})
        self.assertEqual(r["have"], {"accounts": 10, "proxies": 2})
        self.assertEqual(r["short"], {"accounts": 35, "proxies": 13})
        self.assertEqual(fl.f["groups"], [])                                        # nothing is created when short
        self.assertFalse(fl.f["groupMode"])
        self.assertEqual(self.create(fl, b1=3)["short"], {"accounts": 0, "proxies": 1})
        self.assertIn("error", self.create(fl))
        self.assertIn("error", self.create(fl, b1=-1))
        self.assertIn("error", self.create(fl, b1="x"))

    def test_banned_accounts_and_proxies_are_not_used_for_new_groups(self):
        farm, fl = self.setup(accounts=6, proxies=2)
        fl.mark({"target": "accounts", "items": ["user0@mail.com"], "bad": True})
        fl.mark({"target": "proxies", "items": ["9.9.9.0:80"], "bad": True})
        self.assertEqual(self.create(fl, b1=2)["short"], {"accounts": 1, "proxies": 1})
        self.assertTrue(self.create(fl, b1=1)["ok"])
        g = fl.f["groups"][0]
        self.assertNotIn("user0@mail.com", g["accounts"]); self.assertEqual(g["proxy"], "9.9.9.1:80")

    def test_group_mode_seats_only_groups(self):
        farm, fl = self.setup(accounts=10, proxies=3)
        self.create(fl, b1=3)
        seated = {m for s in fl.f["slots"].values() for m in s["members"] if m}
        self.assertEqual(len(seated), 9)
        self.assertNotIn("user9@mail.com", seated)

    def test_one_banned_account_takes_out_only_its_own_group(self):
        farm, fl = self.setup(accounts=9, proxies=3)
        self.create(fl, b3=1)
        hello(fl)
        farm.account_action({"id": "100", "action": "mark_banned"})
        fl.assign()
        st = fl.public_state("manage")
        self.assertEqual([g[3] for g in st["groups"]], ["ban", "ok", "ok"])           # same bundle, the other two keep running
        self.assertIsNone(st["groups"][0][4])
        self.assertEqual(sum(1 for s in fl.f["slots"].values() if s["members"][0]), 2)
        self.assertEqual(st["groupTally"]["ban"], 1)
        self.assertEqual(fl.public_state("main")["alerts"]["ban"], 1)

    def test_one_banned_proxy_takes_out_only_its_own_group(self):
        farm, fl = self.setup(accounts=9, proxies=4)
        self.create(fl, b3=1)
        bad = fl.f["groups"][1]["proxy"]
        r = fl.mark({"target": "proxies", "items": [bad, "8.8.8.8:1"], "bad": True})
        self.assertEqual((r["changed"], r["unknown"]), (1, 1))
        st = fl.public_state("manage")
        self.assertEqual([g[3] for g in st["groups"]], ["ok", "proxy", "ok"])
        self.assertEqual(sum(1 for s in fl.f["slots"].values() if s["members"][0]), 2)
        self.assertEqual(st["proxies"]["bad"], 1)
        d = fl.public_state("group", gid=fl.f["groups"][1]["id"])["group"]
        self.assertTrue(d["proxyBad"]); self.assertEqual(d["freeProxies"], ["9.9.9.3:80"]); self.assertIsNone(d["seat"])
        # replace it with an unused proxy from the pool: the group comes back and its accounts follow the new proxy
        gid = fl.f["groups"][1]["id"]
        self.assertIn("error", fl.group_action({"action": "replace_proxy", "id": gid, "proxy": fl.f["groups"][0]["proxy"]}))
        r = fl.group_action({"action": "replace_proxy", "id": gid})
        self.assertEqual((r["proxy"], r["old"]), ("9.9.9.3:80", bad))
        self.assertEqual([g[3] for g in fl.public_state("manage")["groups"]], ["ok", "ok", "ok"])
        self.assertTrue(all(fl.f["roster"][x]["proxy"] == "9.9.9.3:80" for x in fl.f["groups"][1]["accounts"]))
        self.assertIn(bad, fl.f["proxyPool"]); self.assertIn(bad, fl.f["proxyBad"])     # the old one stays listed as banned
        self.assertIn("error", fl.group_action({"action": "replace_proxy", "id": gid}))  # nothing unused left
        fl.mark({"target": "proxies", "items": [bad], "bad": False})
        self.assertEqual(fl._free_proxies(), [bad])

    def test_marked_account_drops_its_group_and_unmark_brings_it_back(self):
        farm, fl = self.setup(accounts=6, proxies=2, sessions=2)
        self.create(fl, b1=2)
        login = fl.f["groups"][0]["accounts"][1]
        fl.mark({"target": "accounts", "items": [login], "bad": True})
        self.assertEqual(fl._group_state(fl.f["groups"][0]), "hold")                # ban chain: held for the admin, proxy quarantined
        self.assertIn(fl.f["groups"][0]["proxy"], fl.f["proxyQ"])
        self.assertIsNone(fl._find_member(login)[0])
        fl.mark({"target": "accounts", "items": [login], "bad": False})             # "not banned after all": the chain is taken back
        self.assertEqual(fl._group_state(fl.f["groups"][0]), "ok")
        self.assertEqual(fl.f["proxyQ"], {})
        self.assertIsNotNone(fl._find_member(login)[0])

    def test_delete_banned_then_fill(self):
        farm, fl = self.setup(accounts=7, proxies=2, sessions=2)
        self.create(fl, b1=2)
        g = fl.f["groups"][0]
        self.assertIn("error", fl.group_action({"action": "delete_bad", "id": g["id"]}))
        fl.mark({"target": "accounts", "items": [g["accounts"][0]], "bad": True})
        self.assertEqual(fl.group_action({"action": "delete_bad", "id": g["id"]})["removed"], 1)
        self.assertNotIn("user0@mail.com", fl.f["roster"])
        self.assertEqual(fl._group_state(g), "hold")                                # the ban chain holds the group until the admin releases it
        fl.chain_action({"action": "unhold", "id": g["id"]})
        self.assertEqual(fl._group_state(g), "proxy")                               # ... and its proxy sits out its 7 days
        fl.chain_action({"action": "release_proxy", "proxy": g["proxy"]})
        self.assertEqual(fl._group_state(g), "short")
        self.assertEqual(fl.group_action({"action": "fill", "id": g["id"]})["filled"], 1)
        self.assertEqual(g["accounts"][-1], "user6@mail.com")
        self.assertEqual(fl.f["roster"]["user6@mail.com"]["proxy"], g["proxy"])
        self.assertEqual(fl._group_state(g), "ok")
        self.assertIn("error", fl.group_action({"action": "fill", "id": g["id"]}))

    def test_release_bundle_clear_and_renumber(self):
        farm, fl = self.setup(accounts=18, proxies=6, sessions=6)
        self.create(fl, b3=1, b1=3)
        fl.group_action({"action": "release", "id": fl.f["groups"][1]["id"]})
        self.assertEqual(self.names(fl), ["1-1", "1-3", "2-1", "3-1", "4-1"])
        self.assertEqual(fl.f["roster"]["user3@mail.com"]["proxy"], "")
        fl.group_action({"action": "remove_bundle", "bundle": 2})
        fl.group_action({"action": "renumber"})
        self.assertEqual(self.names(fl), ["1-1", "1-2", "2-1", "3-1"])
        self.assertIn("error", fl.group_action({"action": "release", "id": 999}))
        fl.group_action({"action": "clear"})
        self.assertTrue(fl.f["groupMode"]); self.assertEqual(fl.f["groups"], [])
        self.assertTrue(all(e["proxy"] == "" for e in fl.f["roster"].values()))
        self.assertEqual(sum(1 for s in fl.f["slots"].values() for m in s["members"] if m), 0)    # deleted groups leave EMPTY seats (no refill from the queue)
        self.assertEqual(fl.web_launch(), [])
        old = json.loads(json.dumps(farm.s))                                                     # a store saved by the old rule: mode off, seats refilled
        old["fleet"]["groupMode"] = False; old["fleet"].pop("groupsUsed")
        for sl in old["fleet"]["slots"].values():
            sl["members"] = ["user0@mail.com", None, None]
        farm2 = FarmStore(None, clock=farm._now); farm2.s = old
        fl2 = Fleet(farm2)                                                                       # ... is recognised on load by its audit log
        self.assertTrue(fl2.f["groupMode"])
        self.assertEqual(sum(1 for s in fl2.f["slots"].values() for m in s["members"] if m), 0)

    def test_removed_sessions_reseat_waiting_groups(self):
        farm, fl = self.setup(accounts=12, proxies=4, sessions=2)
        self.create(fl, b1=4)
        t = fl.public_state("manage")["groupTally"]
        self.assertEqual((t["seated"], t["noSeat"]), (2, 2))
        self.assertEqual(fl.public_state("main")["alerts"]["noSeat"], 2)
        fl.mark({"target": "proxies", "items": [fl.f["groups"][0]["proxy"]], "bad": True})      # a seat frees up -> next group takes it
        self.assertEqual(fl.f["slots"]["1-1"]["group"], fl.f["groups"][2]["id"])
        fl.set_pc({"pc": 1, "sessions": 1})                                                    # a session is removed
        fl.set_pc({"pc": 2, "sessions": 2})                                                    # seats come back on another PC
        seat = {s["group"] for s in fl.f["slots"].values()}
        self.assertEqual(seat, {g["id"] for g in fl.f["groups"][1:]})

    def test_old_groups_without_a_number_get_one(self):
        farm, fl = self.setup()
        farm.s["fleet"]["groups"] = [{"id": 5, "bundle": 2, "accounts": ["user0@mail.com"], "proxy": ""}, {"id": 6, "bundle": 2, "accounts": ["user1@mail.com"], "proxy": ""}]
        self.assertEqual(self.names(Fleet(farm)), ["2-1", "2-2"])


class Cleanup(unittest.TestCase):
    def setup(self):
        farm, fl, clock = make(sessions=3, accounts=10)
        fl.set_proxy_pool({"proxies": [f"9.9.9.{i}:80" for i in range(5)]})
        fl.group_action({"action": "create", "b1": 2})
        return farm, fl, clock

    def test_summary_counts(self):
        farm, fl, _ = self.setup()
        hello(fl, proxies=[{"id": 1, "name": "p", "ip": "9.9.9.0", "port": 80}])     # 6 Violet profiles, 1 Violet proxy
        fl.mark({"target": "accounts", "items": ["user9@mail.com"], "bad": True})
        fl.mark({"target": "proxies", "items": ["9.9.9.4:80"], "bad": True})
        st = fl.public_state("manage")
        self.assertEqual({k: st["accounts"][k] for k in ("total", "grouped", "unplaced", "bad", "linked", "unlinked")},
                         {"total": 10, "grouped": 6, "unplaced": 4, "bad": 1, "linked": 6, "unlinked": 4})
        self.assertEqual({k: st["proxies"][k] for k in ("total", "grouped", "unused", "bad", "linked", "unlinked")},
                         {"total": 5, "grouped": 2, "unused": 3, "bad": 1, "linked": 1, "unlinked": 4})
        self.assertNotIn("roster", st); self.assertNotIn("proxyPool", st)              # counts only, no per-item lists

    def test_find_and_delete_selected_or_matched(self):
        farm, fl, _ = self.setup()
        r = fl.find("accounts", "USER1")
        self.assertEqual(r["total"], 1); self.assertEqual(r["rows"][0]["name"], "user1@mail.com"); self.assertEqual(r["rows"][0]["group"], "1-1")
        self.assertEqual(fl.find("accounts", "user")["total"], 10)
        self.assertIn("error", fl.find("accounts", " "))
        d = fl.cleanup({"target": "accounts", "what": "items", "items": ["user1@mail.com"], "dry": True})
        self.assertEqual((d["count"], d["groups"]), (1, 1))
        r = fl.cleanup({"target": "accounts", "what": "items", "items": ["user1@mail.com"]})
        self.assertEqual(r["removed"], 1); self.assertNotIn("user1@mail.com", fl.f["roster"])
        r = fl.cleanup({"target": "accounts", "what": "match", "q": "user9"})
        self.assertEqual(r["removed"], 1)
        self.assertIn("error", fl.cleanup({"target": "accounts", "what": "match", "q": ""}))
        px = fl.f["proxyPool"][0]
        self.assertEqual(fl.find("proxies", px.split(":")[0])["rows"][0]["group"], "1-1")
        self.assertEqual(fl.cleanup({"target": "proxies", "what": "items", "items": [px]})["removed"], 1)
        self.assertTrue(fl.f["undo"])

    def test_launch_refusal_text_is_kept_and_cleared(self):
        farm, fl, *_ = self.setup()
        hello(fl)
        pid = fl.f["roster"]["user0@mail.com"]["profileId"]
        fl.report({"pc": 1, "event": "op_result", "op": "launch", "profile": pid, "ok": False, "error": "failed", "message": "x" * 500})
        note = fl.f["roster"]["user0@mail.com"]["launchMsg"]
        self.assertEqual((note["error"], len(note["msg"])), ("failed", 300))
        fl.report({"pc": 1, "event": "op_result", "op": "launch", "profile": pid, "ok": True})
        self.assertNotIn("launchMsg", fl.f["roster"]["user0@mail.com"])

    def test_unregistered_seed_client_makes_the_pc_online(self):
        farm, fl, clock = make()
        fl.hello({"pc": 1, "current": 999, "profiles": [{"id": 999, "name": "seed", "running": True}], "proxies": [], "classes": [], "stage": "FIELD"})
        pc = fl.public_state("main")["pcs"][0]
        self.assertTrue(pc["online"])
        clock.t += 60_000
        self.assertFalse(fl.public_state("main")["pcs"][0]["online"])

    def test_dry_run_counts_without_deleting(self):
        farm, fl, _ = self.setup()
        r = fl.cleanup({"target": "accounts", "what": "all", "dry": True})
        self.assertEqual((r["count"], r["groups"]), (10, 2))
        self.assertEqual(len(fl.f["roster"]), 10); self.assertEqual(fl.f["undo"]["label"], "그룹 만들기 (세션 2개)")

    def test_delete_bad_accounts(self):
        farm, fl, _ = self.setup()
        hello(fl)
        farm.account_action({"id": "100", "action": "mark_banned"})                    # user0, in group 1-1
        fl.mark({"target": "accounts", "items": ["user8@mail.com"], "bad": True})      # unplaced
        r = fl.cleanup({"target": "accounts", "what": "bad"})
        self.assertEqual((r["removed"], r["groups"]), (2, 1))
        self.assertNotIn("user0@mail.com", fl.f["roster"]); self.assertNotIn("user8@mail.com", fl.f["order"])
        self.assertEqual(fl._group_state(fl.f["groups"][0]), "short")
        self.assertEqual(fl.group_action({"action": "fill_all"})["filled"], 1)

    def test_delete_unplaced_unlinked_not_in_all(self):
        farm, fl, _ = self.setup()
        self.assertEqual(fl.cleanup({"target": "accounts", "what": "unlinked"})["error"], "no_violet")   # Violet never reported: refuse
        hello(fl)                                                                      # profiles for user0..5
        self.assertEqual(fl.cleanup({"target": "accounts", "what": "unlinked"})["removed"], 4)
        self.assertEqual(sorted(fl.f["roster"]), [f"user{i}@mail.com" for i in range(6)])
        fl.import_roster({"accounts": [{"id": "extra1"}, {"id": "extra2"}]})
        self.assertEqual(fl.cleanup({"target": "accounts", "what": "unplaced"})["removed"], 2)
        self.assertIn("error", fl.cleanup({"target": "accounts", "what": "not_in", "keep": []}))
        r = fl.cleanup({"target": "accounts", "what": "not_in", "keep": ["user0@mail.com", "user1@mail.com", "user2@mail.com", "zzz"]})
        self.assertEqual(r["removed"], 3)
        self.assertEqual(len(fl.f["groups"]), 1)                                       # a group with no account left is gone
        self.assertEqual(fl.cleanup({"target": "accounts", "what": "all"})["removed"], 3)
        self.assertEqual((fl.f["roster"], fl.f["groups"], fl.f["groupMode"]), ({}, [], False))
        self.assertIn("error", fl.cleanup({"target": "accounts", "what": "nope"}))
        self.assertIn("error", fl.cleanup({"target": "x", "what": "all"}))

    def test_proxy_cleanup(self):
        farm, fl, _ = self.setup()
        self.assertEqual(fl.cleanup({"target": "proxies", "what": "unlinked"})["error"], "no_violet")
        hello(fl, proxies=[{"id": 1, "name": "p", "ip": "9.9.9.0", "port": 80}, {"id": 2, "name": "q", "ip": "9.9.9.1", "port": 80}, {"id": 3, "name": "r", "ip": "9.9.9.2", "port": 80}])
        self.assertEqual(fl.cleanup({"target": "proxies", "what": "unlinked"})["removed"], 2)        # .3 and .4
        fl.mark({"target": "proxies", "items": ["9.9.9.1:80"], "bad": True})
        r = fl.cleanup({"target": "proxies", "what": "bad"})
        self.assertEqual((r["removed"], r["groups"]), (1, 1))
        self.assertEqual(fl.f["proxyBad"], {})
        self.assertEqual(fl._group_state(fl.f["groups"][1]), "noproxy")                # the group lost its proxy
        self.assertEqual(fl.f["roster"][fl.f["groups"][1]["accounts"][0]]["proxy"], "")
        self.assertEqual(fl.cleanup({"target": "proxies", "what": "unplaced"})["removed"], 1)       # .2 is unused
        self.assertEqual(fl.cleanup({"target": "proxies", "what": "not_in", "keep": ["9.9.9.0:80", "1.1.1.1:1"]})["removed"], 0)
        self.assertIn("error", fl.cleanup({"target": "proxies", "what": "not_in", "keep": ["9.9.9.0:80:user:pw"]}))     # credentials are never accepted
        self.assertEqual(fl.cleanup({"target": "proxies", "what": "all"})["removed"], 1)
        self.assertEqual(fl.f["proxyPool"], [])

    def test_undo_restores_accounts_groups_and_seats(self):
        farm, fl, clock = self.setup()
        before = json.dumps([fl.f["roster"], fl.f["order"], fl.f["groups"], fl.f["proxyPool"], {k: s["members"] for k, s in fl.f["slots"].items()}], sort_keys=True)
        fl.cleanup({"target": "accounts", "what": "all"})
        self.assertEqual(fl.public_state("manage")["undo"]["label"], "전체 계정 삭제 10개")
        self.assertTrue(fl.undo()["ok"])
        after = json.dumps([fl.f["roster"], fl.f["order"], fl.f["groups"], fl.f["proxyPool"], {k: s["members"] for k, s in fl.f["slots"].items()}], sort_keys=True)
        self.assertEqual(before, after)
        self.assertTrue(fl.f["groupMode"])
        self.assertIn("error", fl.undo())                                              # one step only
        fl.cleanup({"target": "proxies", "what": "all"})
        clock.t += fleet.UNDO_MS + 1
        self.assertIsNone(fl.public_state("manage")["undo"])                           # expires
        self.assertIn("error", fl.undo())

    def test_audit_log_and_secrets(self):
        farm, fl, _ = self.setup()
        fl.cleanup({"target": "proxies", "what": "unplaced"})
        msgs = [e["msg"] for e in fl.public_state("manage")["audit"]]
        self.assertTrue(any("그룹 만들기" in m for m in msgs)); self.assertTrue(any("미사용 프록시 삭제 3개" in m for m in msgs))
        for _ in range(fleet.MAX_AUDIT + 50):
            fl._audit("x")
        self.assertEqual(len(fl.f["audit"]), fleet.MAX_AUDIT)
        self.assertNotIn("SECRET", json.dumps(farm.s))


class Layout(unittest.TestCase):
    def test_export_import_roundtrip(self):
        farm, fl, _ = make(sessions=3, accounts=9)
        fl.set_proxy_pool({"proxies": [f"9.9.9.{i}:80" for i in range(4)]})
        fl.group_action({"action": "create", "b3": 1})
        fl.mark({"target": "proxies", "items": ["9.9.9.3:80"], "bad": True})
        lay = fl.export_layout()
        self.assertEqual(set(lay), {"v", "exportedAt", "accounts", "accountBad", "proxies", "proxyBad", "groups"})   # ids and host:port only
        self.assertNotIn("SECRET", json.dumps(lay))
        farm2, fl2, _ = make(sessions=3, accounts=2)
        r = fl2.import_layout({"layout": json.loads(json.dumps(lay))})
        self.assertEqual((r["accounts"], r["proxies"], r["groups"]), (9, 4, 3))
        self.assertEqual(fl2.export_layout()["groups"], lay["groups"])
        self.assertEqual(fl2.f["proxyBad"].keys(), {"9.9.9.3:80"})
        self.assertEqual(sum(1 for s in fl2.f["slots"].values() if s.get("group")), 3)
        self.assertTrue(fl2.undo()["ok"]); self.assertEqual(len(fl2.f["roster"]), 2)

    def test_import_rejects_broken_files(self):
        farm, fl, _ = make()
        ok = {"v": 1, "accounts": ["a", "b", "c"], "proxies": ["1.1.1.1:1"], "groups": [{"bundle": 1, "n": 1, "accounts": ["a", "b", "c"], "proxy": "1.1.1.1:1"}]}
        for bad in ({}, {**ok, "v": 2}, {**ok, "groups": [{"bundle": 1, "n": 1, "accounts": ["a", "zz"], "proxy": ""}]},
                    {**ok, "groups": ok["groups"] * 2}, {**ok, "groups": [{"bundle": 1, "n": 1, "accounts": ["a"], "proxy": "2.2.2.2:2"}]}, {**ok, "groups": [{"x": 1}]}):
            self.assertIn("error", fl.import_layout({"layout": bad}))
        self.assertEqual(len(fl.f["roster"]), 6)                                       # nothing was changed by the rejected files
        self.assertTrue(fl.import_layout({"layout": ok})["ok"])



class WebSync(unittest.TestCase):
    def test_computers_online_and_bans_from_the_web_page(self):
        farm, fl, clock = make(sessions=2, accounts=4)
        self.assertFalse(fl.public_state("main")["pcs"][0]["online"])
        r = fl.web_sync({"computers": [{"name": "1", "online": True}, {"name": "2", "online": True}, {"name": "dev", "online": True}],
                         "profiles": [{"name": "user0@mail.com", "banned": True, "ban": "Game account blocked"},
                                      {"name": "user1@mail.com", "banned": False, "ban": ""}], "complete": True})
        self.assertEqual((r["marked"], r["cleared"]), (1, 0))
        pcs = {p["pc"]: p for p in fl.public_state("main")["pcs"]}
        self.assertTrue(pcs[1]["online"] and pcs[2]["online"] and set(pcs) == {1, 2})     # PC 2 is recognised straight from the web page
        self.assertEqual(pcs[1]["clients"], 0)
        self.assertTrue(fl._acct_bad("user0@mail.com") and not fl._acct_bad("user1@mail.com"))
        self.assertIn("blocked", fl.f["roster"]["user0@mail.com"]["banText"])
        clock.t += 200_000
        self.assertFalse(fl.public_state("main")["pcs"][0]["online"])                      # no report for 3 min: offline again

    def test_agent_ban_is_passed_on_to_v1(self):
        farm, fl, clock = make(sessions=2, accounts=4)
        got = []
        fl.on_ban = got.extend
        fl.web_sync({"profiles": [{"name": "user0@mail.com", "banned": True, "ban": "Game account blocked"}], "complete": True})
        self.assertEqual([b["car"] for b in got], ["user0@mail.com"])
        self.assertNotIn("why", got[0])                                    # the site's ban text stays in the hub
        fl.web_sync({"profiles": [{"name": "user0@mail.com", "banned": True, "ban": "Game account blocked"}], "complete": True})
        self.assertEqual(len(got), 1)                                      # the same ban is passed on once

    def test_ban_mark_is_removed_only_when_it_came_from_the_web(self):
        farm, fl, clock = make(sessions=2, accounts=3)
        fl.mark({"target": "accounts", "items": ["user2@mail.com"], "bad": True})              # by hand
        fl.web_sync({"profiles": [{"name": "user0@mail.com", "banned": True, "ban": "x"}, {"name": "user2@mail.com", "banned": False}], "complete": True})
        fl.web_sync({"profiles": [{"name": "user0@mail.com", "banned": False, "ban": ""}, {"name": "user2@mail.com", "banned": False}], "complete": True})
        self.assertFalse(fl._acct_bad("user0@mail.com"))
        self.assertTrue(fl._acct_bad("user2@mail.com"))                                        # the manual mark stays

    def test_unnamed_profile_with_masked_email_is_matched_when_unique(self):
        farm, fl, clock = make(sessions=2, accounts=2)
        fl.import_roster({"accounts": [{"id": "kinabc@yahoo.com"}, {"id": "leixyz@yahoo.com"}, {"id": "leiqqq@yahoo.com"}]})
        r = fl.web_sync({"profiles": [{"name": "old-name", "email": "kin***@yahoo.com", "banned": True, "ban": "blocked"},
                                      {"name": "lei***@yahoo.com", "banned": True, "ban": "blocked"}], "complete": True})
        self.assertEqual(r["marked"], 1)                                                   # kin*** fits one login; lei*** fits two: left alone
        self.assertTrue(fl._acct_bad("kinabc@yahoo.com"))
        self.assertFalse(fl._acct_bad("leixyz@yahoo.com") or fl._acct_bad("leiqqq@yahoo.com"))

    def test_duplicate_profile_names_are_skipped(self):
        farm, fl, clock = make(sessions=2, accounts=2)
        r = fl.web_sync({"profiles": [{"name": "user0@mail.com", "banned": True, "ban": "x"}, {"name": "user0@mail.com", "banned": False}], "complete": True})
        self.assertEqual((r["marked"], r["ambiguous"]), (0, 1))
        self.assertFalse(fl._acct_bad("user0@mail.com"))


class MassBanHalt(unittest.TestCase):
    def profs(self, n, banned):
        return [{"name": f"user{i}@mail.com", "banned": i in banned, "ban": "x" if i in banned else ""} for i in range(n)]

    def test_five_new_bans_within_an_hour_halt_everything(self):
        farm, fl, clock = make(sessions=1, accounts=8)
        fl.web_sync({"profiles": self.profs(8, {0}), "complete": True})            # baseline: ban 0 already existed
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3}), "complete": True})
        self.assertFalse(fl.f["halt"]["on"])                                         # 3 new bans: still running
        clock.t += 10 * 60_000
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3, 4, 5}), "complete": True})
        self.assertTrue(fl.f["halt"]["on"] and fl.public_state("main")["halt"]["on"])
        self.assertEqual(fl._decide("100", 1), {"action": "finish", "mode": "terminate", "reason": "halt"})
        self.assertEqual(fl._ops(1), [])
        fl.f["prov"]["on"] = True
        self.assertEqual(fl._create_ops(1), [])

    def test_old_bans_do_not_count_after_an_hour(self):
        farm, fl, clock = make(sessions=1, accounts=8)
        fl.web_sync({"profiles": self.profs(8, set()), "complete": True})
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3}), "complete": True})
        clock.t += 61 * 60_000
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3, 4}), "complete": True})
        self.assertFalse(fl.f["halt"]["on"])                                         # only 1 new ban inside the last hour

    def test_baseline_bans_never_trigger_and_resume_acknowledges(self):
        farm, fl, clock = make(sessions=1, accounts=8)
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3, 4, 5}), "complete": True})
        self.assertFalse(fl.f["halt"]["on"])                                         # the first look is the baseline
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3, 4, 5, 6}), "complete": True})
        self.assertFalse(fl.f["halt"]["on"])
        self.assertTrue(fl.halt_set({"action": "halt"})["ok"] and fl.f["halt"]["on"])
        self.assertTrue(fl.halt_set({"action": "resume"})["ok"] and not fl.f["halt"]["on"])
        self.assertIn("error", fl.halt_set({"action": "x"}))

    def test_resume_does_not_retrigger_on_the_same_bans(self):
        farm, fl, clock = make(sessions=1, accounts=8)
        fl.web_sync({"profiles": self.profs(8, set()), "complete": True})
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3, 4}), "complete": True})
        self.assertTrue(fl.f["halt"]["on"])
        fl.halt_set({"action": "resume"})
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3, 4}), "complete": True})
        self.assertFalse(fl.f["halt"]["on"])
        fl.web_sync({"profiles": self.profs(8, {0, 1, 2, 3, 4, 5}), "complete": True})
        self.assertFalse(fl.f["halt"]["on"])                                         # one new ban only


class WebLaunch(unittest.TestCase):
    def seated_now(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        clock.t += 2 * 60_000                                        # (the server did not just start)
        for _ in range(900):                                         # walk the clock until some seat has a scheduled account ...
            cur = fl._locate(fl._pc_slots(1)[0], clock.t)["cur"]
            if cur and clock.t - cur["start"] > 3 * 60_000 and cur["end"] - clock.t > 20 * 60_000:
                break                                                # ... whose spreading delay (at most a minute) is over
            clock.t += 60_000
        fl.f["pcs"]["1"]["web"] = clock.t                            # the agent saw the computer online
        return farm, fl, clock

    def test_scheduled_account_is_handed_to_the_agent_once(self):
        farm, fl, clock = self.seated_now()
        got = fl.web_launch()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["pc"], 1)
        self.assertEqual(got[0]["profile"], got[0]["login"])
        self.assertEqual(fl.web_launch(), [])                                       # not again within 2 min
        clock.t += fleet.LAUNCH_RETRY_MS + 1
        fl.f["pcs"]["1"]["web"] = clock.t
        self.assertEqual(len(fl.web_launch()), 1)

    def test_running_banned_tower_and_halt_block_it(self):
        farm, fl, clock = self.seated_now()
        login = fl.web_launch()[0]["login"]
        clock.t += fleet.LAUNCH_RETRY_MS + 1
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True,
                     "profiles": [{"name": login, "banned": False, "pcBadge": "on 1"}]})
        self.assertEqual(fl.web_launch(), [])                                       # the site says it is already active
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True, "profiles": [{"name": login, "banned": False}]})
        fl.f["roster"][login]["bad"] = True
        self.assertEqual(fl.web_launch(), [])                                       # banned accounts are never launched
        fl.f["roster"][login].pop("bad")
        fl.f["pcs"]["1"]["lastSeen"] = clock.t
        fl.f["issued"].clear()                                                      # (the web_sync above already handed it out once)
        self.assertEqual(len(fl.web_launch()), 1)                                   # a tower there does not matter: the agent presses Launch
        fl.f["issued"].clear()
        fleet.LAUNCH_VIA_WEB = False
        try:
            self.assertEqual(fl.web_launch(), [])                                   # (old mode) a live tower launches by itself
        finally:
            fleet.LAUNCH_VIA_WEB = True
        fl.f["pcs"]["1"]["lastSeen"] = None
        fl.halt_set({"action": "halt"})
        self.assertEqual(fl.web_launch(), [])

    def test_tower_gets_no_launch_ops_by_default(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        for _ in range(400):
            if any(fl._locate(sl, clock.t)["cur"] for sl in fl._pc_slots(1)):
                break
            clock.t += 60_000
        hello(fl)
        self.assertEqual([o for o in fl._ops(1) if o["op"] == "launch"], [])

    def test_web_sync_returns_the_launch_list(self):
        farm, fl, clock = self.seated_now()
        r = fl.web_sync({"computers": [{"name": "1", "online": True}], "profiles": [], "complete": True})
        self.assertEqual(len(r["launch"]), 1)                                       # the report that shows the PC online already returns it


class FastRotation(unittest.TestCase):
    """시험 교대: one seat plays short blocks A -> B -> C -> A for a while, launched and closed like a real shift change."""
    def setUp(self):
        self.farm, self.fl, self.clock = make(sessions=2, accounts=6)
        self.clock.t += 2 * 60_000
        self.fl.f["pcs"]["1"]["web"] = self.clock.t

    def test_blocks_turn_in_order_and_end_by_themselves(self):
        fl, clock = self.fl, self.clock
        self.assertIn("error", fl.fast_set({"seat": "1-1", "minutes": 3}))
        self.assertIn("error", fl.fast_set({"seat": "9-9", "minutes": 10}))
        t0 = clock.t
        self.assertTrue(fl.fast_set({"seat": "1-1", "minutes": 10})["ok"])
        slot = fl.f["slots"]["1-1"]
        for m, idx in ((1, 0), (11, 1), (21, 2), (31, 0), (59, 2)):
            clock.t = t0 + m * 60_000
            cur = fl._locate(slot, clock.t)["cur"]
            self.assertEqual((cur["idx"], cur["end"] - cur["start"]), (idx, 10 * 60_000), m)
        clock.t = t0 + 11 * 60_000
        self.assertEqual(fl._scheduled("user1@mail.com")[2]["start"], t0 + 10 * 60_000)        # B's turn ...
        self.assertIsNone(fl._scheduled("user0@mail.com")[2])                                     # ... not A's
        st = fl.public_state()
        seat = next(x for x in st["slots"] if x["key"] == "1-1")
        self.assertEqual((seat["fast"]["min"], seat["fast"]["only"]), (10, True))
        clock.t = t0 + fleet.FAST_MAX_MS + 60_000                                                  # over: the seat's own plan
        own = locate(fl._slot_seed("1-1"), slot["offset"], clock.t)
        self.assertEqual(fl._locate(slot, clock.t)["next"], own["next"])
        if own["cur"]:                                                                            # a block that began during the test runs on
            self.assertEqual(fl._locate(slot, clock.t)["cur"]["idx"], own["cur"]["idx"])
        self.assertIsNone(next(x for x in fl.public_state()["slots"] if x["key"] == "1-1")["fast"])

    def test_only_that_seat_is_launched_and_off_restores_the_plan(self):
        fl, clock = self.fl, self.clock
        t0 = clock.t
        fl.fast_set({"seat": "1-1", "minutes": 10})
        clock.t = t0 + 3 * 60_000                                                                 # past the spreading delay
        fl.f["pcs"]["1"]["web"] = clock.t
        got = fl.web_launch()
        self.assertEqual([g["login"] for g in got], ["user0@mail.com"])                            # A first, the other seat not at all
        clock.t = t0 + 13 * 60_000
        fl.f["pcs"]["1"]["web"] = clock.t
        fl.f["issued"].clear()
        self.assertEqual([g["login"] for g in fl.web_launch()], ["user1@mail.com"])                # then B
        self.assertTrue(fl.fast_set({"minutes": 0})["ok"])
        slot = fl.f["slots"]["1-1"]
        self.assertEqual(fl._locate(slot, clock.t), locate(fl._slot_seed("1-1"), slot["offset"], clock.t))
        self.assertIsNone(fl.f["fast"])


class FillIdle(unittest.TestCase):
    """빈 시간 채우기: a seat whose own accounts may not play runs a NEW account without a seat - never two games on one proxy."""
    def setup(self, sessions, accounts):
        self.farm, self.fl, self.clock = make(sessions=sessions, accounts=accounts)
        hello(self.fl, profiles=[{"id": 100 + i, "name": f"user{i}@mail.com", "running": False} for i in range(accounts)])
        self.clock.t += 2 * 60_000
        slots = [self.fl.f["slots"][f"1-{n}"] for n in range(1, sessions + 1)]
        for _ in range(2000):                                   # a moment when every seat is inside a long block
            curs = [self.fl._locate(sl, self.clock.t)["cur"] for sl in slots]
            if all(c and self.clock.t - c["start"] > 3 * 60_000 and c["end"] - self.clock.t > HOUR for c in curs):
                break
            self.clock.t += 60_000
        self.fl.f["pcs"]["1"]["web"] = self.clock.t
        return slots

    def done(self, *pids):
        for pid in pids:
            self.farm.s["accounts"][str(pid)].update(state="COMPLETE")

    def test_an_idle_seat_runs_a_new_account_without_a_seat_and_gives_it_back(self):
        slot, = self.setup(1, 6)                                # seat 1-1: user0-2; no seat: user3-5
        fl, farm, now = self.fl, self.farm, self.clock.t
        own = fl._turn(slot, now)
        self.assertIn(own, slot["members"])
        self.done(100, 101, 102)                                # the seat's accounts may not play
        self.assertEqual(fl._turn(slot, now), "user3@mail.com")
        self.assertIsNotNone(fl._scheduled("user3@mail.com")[2])
        self.assertEqual([g["login"] for g in fl.web_launch()], ["user3@mail.com"])
        self.assertEqual(fl._decide("103", 1)["action"], "level")
        view = next(x for x in fl.public_state("part", 1)["slots"] if x["key"] == "1-1")
        self.assertEqual((view["fill"]["login"], view["turn"]), ("user3@mail.com", None))
        farm.s["accounts"]["103"]["lastSeen"] = now             # the filler plays ...
        idx = slot["members"].index(own)
        farm.s["accounts"][str(100 + idx)].update(state="NEW")  # ... and the block's own account may play again
        self.assertEqual(fl._turn(slot, now), own)
        self.assertEqual(fl._decide("103", 1)["action"], "finish")                       # the filler closes
        fl.f["issued"].clear()
        self.assertEqual(fl.web_launch(), [])                                              # the own account waits until it is closed
        self.clock.t += fleet.ALIVE_MS + 1000
        fl.f["pcs"]["1"]["web"] = self.clock.t
        self.assertEqual([g["login"] for g in fl.web_launch()], [own])
        farm.s["settings"]["fillIdle"] = False                                             # switched off: no filler at all
        self.done(100, 101, 102)
        self.assertIsNone(fl._turn(slot, self.clock.t))

    def test_one_game_per_proxy(self):
        s1, s2 = self.setup(2, 9)                               # seats 1-1, 1-2; no seat: user6-8
        fl, farm, now = self.fl, self.farm, self.clock.t
        r = fl.f["roster"]
        r["user7@mail.com"]["proxy"] = r["user6@mail.com"]["proxy"]          # two accounts on one proxy
        self.done(*range(100, 106))
        got = {fl._turn(s1, now), fl._turn(s2, now)}
        self.assertEqual(got, {"user6@mail.com", "user8@mail.com"})          # user7 shares user6's proxy: never both
        fl.f["fill"].clear(); fl._fill_miss = {}
        farm.s["accounts"]["108"]["lastSeen"] = now                          # user8's proxy is in use by a running game ...
        r["user8@mail.com"]["proxy"] = "10.9.9.9:80"
        r["user1@mail.com"]["proxy"] = "10.9.9.9:80"
        farm.s["accounts"]["101"]["lastSeen"] = now                          # ... user1 (no turn) runs on it
        fl._pxb = None
        got = {fl._turn(s1, now), fl._turn(s2, now)}
        self.assertNotIn("user8@mail.com", got)
        self.assertIn("user6@mail.com", got)


class ForceAndRefresh(unittest.TestCase):
    def test_force_launch_ignores_the_schedule_and_is_taken_once(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        r = fl.force_set({"logins": ["user0@mail.com", "nobody@x.com"]})
        self.assertEqual((r["queued"], r["skipped"]), (1, ["nobody@x.com"]))
        self.assertEqual(fl.force_set({"logins": ["user0@mail.com"]})["queued"], 0)             # not queued twice
        ask = fl.web_sync({"ask": True})
        self.assertEqual(ask["launch"], [{"pc": 1, "profile": "user0@mail.com", "login": "user0@mail.com", "forced": True}])
        self.assertEqual(fl.web_sync({"ask": True})["launch"], [])                              # handed out once

    def test_running_profiles_and_halt_are_not_forced(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        fl.f["webRun"], fl.f["webRunAt"] = {"user1@mail.com": 1}, clock.t
        r = fl.force_set({"logins": ["user1@mail.com"]})
        self.assertEqual((r["queued"], r["running"]), (0, ["user1@mail.com"]))
        fl.halt_set({"action": "halt"})
        self.assertEqual(fl.force_set({"logins": ["user0@mail.com"]}), {"error": "halt"})

    def test_stale_forced_requests_drop(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        fl.force_set({"logins": ["user0@mail.com"]})
        clock.t += 700_000
        self.assertEqual(fl.web_sync({"ask": True})["launch"], [])

    def test_refresh_flag_lives_until_the_next_full_report(self):
        farm, fl, clock = make()
        fl.force_set({"action": "refresh"})
        self.assertTrue(fl.web_sync({"ask": True})["readNow"])
        fl.web_sync({"computers": [], "profiles": [], "complete": True})
        self.assertFalse(fl.web_sync({"ask": True})["readNow"])


class ActiveOnSite(unittest.TestCase):
    def test_active_badge_marks_the_session_running(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        for _ in range(400):
            if any(fl._locate(sl, clock.t)["cur"] for sl in fl._pc_slots(1)):
                break
            clock.t += 60_000
        slot = fl._pc_slots(1)[0]
        login = slot["members"][fl._locate(slot, clock.t)["cur"]["idx"]]
        self.assertEqual(fl.public_state("main")["summary"]["sessions"]["on"], 0)
        fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True,
                     "profiles": [{"name": login, "banned": False, "pcBadge": "on 1"}]})
        st = fl.public_state("main")
        self.assertEqual(st["summary"]["sessions"]["on"], 1)                        # no game script reported, the site says it runs
        self.assertEqual(st["pcs"][0]["clients"], 1)
        self.assertTrue(fl._member(login, clock.t)["online"])
        clock.t += 200_000                                                          # the agent went quiet: the claim expires
        self.assertEqual(fl.public_state("main")["summary"]["sessions"]["on"], 0)


class Provisioning(unittest.TestCase):
    def _fl(self, accounts=6):
        import tempfile
        from secrets_store import SecretStore
        clock = Clock()
        farm = FarmStore(None, clock=clock)
        self.dir = tempfile.mkdtemp()
        store = SecretStore(os.path.join(self.dir, "secrets.enc"), "tok")
        fl = Fleet(farm, store)
        fl.set_pc({"pc": 1, "sessions": 2})
        fl.secrets_import({"accounts": [{"id": f"acc{i}", "pw": f"PW{i}"} for i in range(accounts)],
                           "proxies": [{"ip": f"10.0.0.{i}", "port": "80", "user": f"pu{i}", "pw": f"PXPW{i}"} for i in range(2)]})
        self.assertTrue(fl.group_action({"action": "create", "b1": 2})["ok"])
        return farm, fl, clock, store

    def test_secrets_never_reach_state_logs_or_snapshots(self):
        farm, fl, clock, store = self._fl()
        blob = json.dumps(farm.s) + json.dumps(fl.export_layout()) + json.dumps(fl.public_state("manage"))
        for x in ("PW0", "PW5", "pu0", "PXPW1"):
            self.assertNotIn(x, blob)
        fl.cleanup({"target": "accounts", "what": "all"})
        with open(os.path.join(self.dir, "secrets.enc"), "rb") as fh:
            self.assertNotIn(b"PW0", fh.read())                            # encrypted on disk
        self.assertEqual(store.counts()["accounts"], 0)                    # dropped accounts forget their passwords

    def test_create_goes_group_by_group_with_group_name_and_proxy(self):
        farm, fl, clock, store = self._fl()
        self.assertEqual(fl._create_ops(1), [])                            # not started
        self.assertIn("error", fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "ftp"}))
        fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})
        self.assertEqual(fl._create_ops(2), [])                            # other PC gets nothing
        g1 = sorted(fl.f["groups"], key=lambda g: (g["bundle"], g["n"]))[0]
        ops = [fl._create_ops(1)[0]]
        self.assertEqual(fl._create_ops(1), [])                            # load spreading: never two requests in the same moment
        for i in range(2):
            fl.report({"pc": 1, "event": "op_result", "op": "create", "login": ops[-1]["login"], "ok": True, "profileId": 50 + i})
            clock.t += fleet.PROV_GAP_MAX_MS
            ops.append(fl._create_ops(1)[0])
        self.assertEqual([o["login"] for o in ops], g1["accounts"])        # the whole first group, nothing from the second
        self.assertEqual([o["name"] for o in ops], [f"{fl._gname(g1)}-{c}" for c in "ABC"])
        host, _, port = g1["proxy"].rpartition(":")
        self.assertEqual(ops[0]["proxy"]["ip"], host)
        self.assertTrue(ops[0]["proxy"]["user"].startswith("pu") and ops[0]["password"].startswith("PW"))
        clock.t += fleet.PROV_GAP_MAX_MS
        self.assertEqual(fl._create_ops(1), [])
        self.assertTrue(fl.f["prov"]["on"])                                # still waiting for the answers of this group
        fl.report({"pc": 1, "event": "op_result", "op": "create", "login": ops[-1]["login"], "ok": True, "profileId": 52})
        self.assertEqual(fl._create_ops(1), [])                            # 1 group asked, done
        self.assertFalse(fl.f["prov"]["on"])
        self.assertEqual(fl.f["prov"]["left"], 0)

    def test_no_profile_for_a_held_or_banned_group_or_a_banned_proxy(self):
        farm, fl, clock, store = self._fl()
        g1, g2 = sorted(fl.f["groups"], key=lambda g: (g["bundle"], g["n"]))
        fl.prov_set({"action": "start", "pc": 1, "count": 2, "type": "socks5"})
        fl.mark({"target": "accounts", "items": [g1["accounts"][2]], "bad": True})     # a banned account: its group is held
        op = fl._create_ops(1)[0]
        self.assertIn(op["login"], g2["accounts"])                                      # the held group is skipped
        self.assertEqual(op["proxy"]["ip"], g2["proxy"].rpartition(":")[0])
        fl.mark({"target": "proxies", "items": [g2["proxy"]], "bad": True})            # now the other group's proxy is banned
        clock.t += fleet.PROV_GAP_MAX_MS
        fl.f["issued"].clear()
        self.assertEqual(fl._create_ops(1), [])                                        # nothing at all: no profile on a banned proxy
        self.assertFalse(fl.f["prov"]["on"])
        self.assertIn("건너뜀", fl.f["prov"]["err"])

    def test_undo_and_layout_import_never_take_a_ban_back(self):
        farm, fl, clock, store = self._fl()
        g1 = sorted(fl.f["groups"], key=lambda g: (g["bundle"], g["n"]))[0]
        lay = fl.export_layout()
        bad_login, bad_px = g1["accounts"][0], g1["proxy"]
        fl._snapshot("before the proxy mark")
        fl.mark({"target": "proxies", "items": [bad_px], "bad": True})
        self.assertTrue(fl.undo()["ok"])
        self.assertIn(bad_px, fl.f["proxyBad"])                                        # still banned after 되돌리기
        fl.mark({"target": "accounts", "items": [bad_login], "bad": True})            # (an account ban clears the undo itself)
        self.assertTrue(fl.import_layout({"layout": json.loads(json.dumps(lay))})["ok"])  # a layout saved before the marks
        self.assertTrue(fl.f["roster"][bad_login].get("bad"))
        self.assertIn(bad_px, fl.f["proxyBad"])
        self.assertNotIn(bad_login, fl._free_accounts())
        self.assertNotIn(bad_px, fl._free_proxies())

    def test_hourly_cap_and_profile_is_linked_by_reported_id_or_remembered_name(self):
        farm, fl, clock, store = self._fl()
        fl.prov_set({"action": "start", "pc": 1, "count": 2, "type": "http"})
        fl.f["prov"]["times"] = [clock.t - 1000] * fl_prov_cap()
        self.assertEqual(fl._create_ops(1), [])                            # 25 creates in the last hour: wait
        clock.t += 3_700_000
        op = fl._create_ops(1)[0]
        self.assertTrue(op["name"].endswith("-A"))
        fl.report({"pc": 1, "event": "op_result", "op": "create", "login": op["login"], "ok": True, "profileId": 5})
        self.assertEqual(fl.f["roster"][op["login"]]["profileId"], 5)      # linked straight from the reported id
        self.assertEqual(fl.f["roster"][op["login"]]["profName"], op["name"])
        fl.f["roster"][op["login"]]["profileId"] = None                     # e.g. the id was lost: the remembered name finds it again
        fl.hello({"pc": 1, "profiles": [{"id": 9, "name": op["name"], "running": False}], "proxies": [], "classes": [], "stage": "FIELD"})
        self.assertEqual(fl.f["roster"][op["login"]]["profileId"], 9)

    def test_settings_profiles_read_by_the_tower_are_offered(self):
        farm, fl, clock, store = self._fl()
        fl.hello({"pc": 1, "profiles": [], "proxies": [], "classes": [], "stage": "FIELD", "settingsProfiles": ["Classic A", "Classic B"]})
        self.assertEqual(fl._prov_status()["settingsList"], ["Classic A", "Classic B"])

    def test_new_groups_prefer_accounts_and_proxies_with_stored_credentials(self):
        import tempfile
        from secrets_store import SecretStore
        farm = FarmStore(None, clock=Clock())
        fl = Fleet(farm, SecretStore(os.path.join(tempfile.mkdtemp(), "s.enc"), "tok"))
        fl.set_pc({"pc": 1, "sessions": 2})
        fl.import_roster({"accounts": [{"id": f"a{i}"} for i in range(6)]})            # no passwords yet
        fl.set_proxy_pool({"proxies": ["1.1.1.1:80", "2.2.2.2:80"]})
        fl.secrets_import({"accounts": [{"id": "a4", "pw": "x"}, {"id": "a5", "pw": "x"}, {"id": "a3", "pw": "x"}],
                           "proxies": [{"ip": "2.2.2.2", "port": "80", "user": "u", "pw": "p"}]})
        self.assertTrue(fl.group_action({"action": "create", "b1": 1})["ok"])
        g = fl.f["groups"][0]
        self.assertEqual(sorted(g["accounts"]), ["a3", "a4", "a5"])
        self.assertEqual(g["proxy"], "2.2.2.2:80")

    def test_no_groups_no_start(self):
        farm, fl, clock, store = self._fl()
        fl.cleanup({"target": "groups", "what": "all"}) if False else None
        fl.f["groups"] = []
        self.assertIn("error", fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "http"}))

    def test_failed_create_reports_without_password(self):
        farm, fl, clock, store = self._fl()
        fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})
        op = fl._create_ops(1)[0]
        fl.report({"pc": 1, "event": "op_result", "op": "create", "login": op["login"], "ok": False, "error": "limit", "message": "too many"})
        self.assertFalse(fl.f["prov"]["on"])
        self.assertIn("limit", fl._prov_status()["err"])
        self.assertNotIn("PW0", json.dumps(farm.s))

    def test_store_fails_closed_without_key(self):
        from secrets_store import SecretStore
        fl = Fleet(FarmStore(None, clock=Clock()), SecretStore("/tmp/none.enc", None))
        self.assertIn("error", fl.secrets_import({"accounts": [{"id": "a", "pw": "p"}]}))
        self.assertEqual(fl.f["roster"], {})


def fl_prov_cap():
    return fleet.PROV_PER_HOUR


class Views(unittest.TestCase):
    def test_views_send_only_their_slice(self):
        farm, fl, _ = make(sessions=2, accounts=6)
        fl.set_pc({"pc": 2, "sessions": 2})
        main = fl.public_state("main")
        self.assertNotIn("slots", main); self.assertNotIn("groups", main)
        self.assertEqual([c["sq"] for c in main["pcCards"]], ["pp", "ee"])
        self.assertEqual(main["summary"]["sessions"], {"total": 4, "on": 0, "waiting": 2, "empty": 2})
        self.assertEqual(main["summary"]["accounts"]["NEW"], 6)
        part = fl.public_state("part", 2)
        self.assertEqual([s["key"] for s in part["slots"]], ["2-1", "2-2"])            # only the chosen PC
        self.assertIn("span", part["slots"][0])
        self.assertEqual(fl.public_state("part", 77)["sel"], 1)                        # unknown PC -> the first one
        self.assertIsNone(fl.public_state("group", gid=1)["group"])

    def test_main_lists_leveling_and_soon_on(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        hello(fl)
        farm.s["accounts"]["100"].update(activity="leveling", level=7)
        farm.s["accounts"]["101"].update(state="WAIT", waitUntil=clock.t + 5 * HOUR)
        main = fl.public_state("main")
        self.assertEqual(main["leveling"]["top"], [{"login": "user0@mail.com", "seat": "1-1", "level": 7}])
        self.assertEqual(main["soonOn"]["top"], [{"login": "user1@mail.com", "until": clock.t + 5 * HOUR}])
        self.assertEqual(main["summary"]["accounts"], {"NEW": 2, "WAIT": 1, "ON": 0, "CPL": 0, "ERR": 0})      # by State only (a NEW account leveling is NEW)
        farm.s["accounts"]["102"].update(state="COMPLETE")
        self.assertEqual(fl.public_state("main")["summary"]["accounts"]["CPL"], 1)

    def test_state_response_etag_ignores_the_clock_and_cache_follows_actions(self):
        farm, fl, clock = make()
        e1, body1, _ = fl.state_response("main")
        clock.t += 3000; fl._cache.clear()
        e2, body2, _ = fl.state_response("main")
        self.assertEqual(e1, e2)                                                       # nothing changed -> same etag -> 304
        self.assertEqual(json.loads(body2)["view"], "main")
        fl.set_pc({"pc": 3, "sessions": 1})
        self.assertEqual(fl.state_response("main")[0], e2)                             # within the TTL the cached view is served
        fl.touch()                                                                     # a dashboard action invalidates it at once
        e3, body3, _ = fl.state_response("main")
        self.assertNotEqual(e3, e2); self.assertEqual(len(json.loads(body3)["pcs"]), 2)

    def test_big_bodies_come_gzipped(self):
        import gzip
        farm, fl, _ = make(sessions=40, accounts=120)
        etag, body, packed = fl.state_response("part", 1)
        self.assertEqual(gzip.decompress(packed), body)
        self.assertLess(len(packed), len(body) // 3)

    def test_locate_cache_matches_locate(self):
        farm, fl, clock = make(sessions=3, accounts=9)
        for step in (0, 7 * 60_000, 3 * HOUR, 5 * HOUR, 26 * HOUR, -9 * HOUR, 8 * DAY):
            clock.t += step
            for slot in fl._ordered_slots():
                key = f"{slot['pc']}-{slot['n']}"
                self.assertEqual(fl._locate(slot, clock.t), locate(fl._slot_seed(key), slot["offset"], clock.t))

    def test_member_index_follows_reassignment(self):
        farm, fl, _ = make(sessions=1, accounts=4)
        self.assertEqual(fl._find_member("user1@mail.com")[1], 1)
        self.assertIsNone(fl._find_member("user3@mail.com")[0])
        fl.roster_action({"login": "user1@mail.com", "action": "remove"})
        self.assertIsNone(fl._find_member("user1@mail.com")[0])
        self.assertEqual(fl._find_member("user3@mail.com")[1], 1)

class BanKindTest(unittest.TestCase):
    def test_kinds(self):
        from fleet import ban_kind
        self.assertEqual(ban_kind("Reported suspension Temp ban Reported: 3 days ago"), "temp")
        self.assertEqual(ban_kind("Reported suspension Perma ban"), "perma")
        self.assertEqual(ban_kind("Perma ban (was a temp ban)"), "perma")
        self.assertEqual(ban_kind("blocked"), "unknown")
        self.assertEqual(ban_kind(None), "unknown")


if __name__ == "__main__":
    unittest.main()
