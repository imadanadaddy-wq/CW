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
        self.assertEqual(r["cmd"]["runUntil"], fl._scheduled("user0@mail.com")[2]["end"])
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
        with self.assertRaises(ValueError):
            fl.report({"event": "heartbeat", "account": "1"})


class ProxyPool(unittest.TestCase):
    def test_pool_add_remove_and_set_proxy(self):
        farm, fl, _ = make()
        r = fl.set_proxy_pool({"proxies": ["9.9.9.1:8080", "9.9.9.2:81", "bad", "9.9.9.1:8080"]})
        self.assertEqual(r["total"], 2)
        self.assertIn("error", fl.roster_action({"login": "user0@mail.com", "action": "set_proxy", "proxy": "1.1.1.1:1"}))
        self.assertTrue(fl.roster_action({"login": "user0@mail.com", "action": "set_proxy", "proxy": "9.9.9.1:8080"})["ok"])
        self.assertEqual(fl.public_state()["roster"][0]["proxy"], "9.9.9.1:8080")
        fl.set_proxy_pool({"proxies": ["9.9.9.1:8080"], "mode": "remove"})
        st = fl.public_state()
        self.assertEqual(st["proxyPool"], ["9.9.9.2:81"])
        self.assertEqual(st["roster"][0]["proxy"], "")            # removed from the pool -> cleared from the account

    def test_import_without_proxy_keeps_the_chosen_one(self):
        farm, fl, _ = make()
        fl.set_proxy_pool({"proxies": ["9.9.9.1:8080"]})
        fl.roster_action({"login": "user0@mail.com", "action": "set_proxy", "proxy": "9.9.9.1:8080"})
        fl.import_roster({"accounts": [{"id": "user0@mail.com"}]})
        self.assertEqual(fl.public_state()["roster"][0]["proxy"], "9.9.9.1:8080")

    def test_span_covers_the_day(self):
        farm, fl, _ = make()
        slot = fl.public_state()["slots"][0]
        self.assertGreater(slot["span"][-1]["end"] - slot["span"][0]["start"], 24 * HOUR)


class Groups(unittest.TestCase):
    def setup(self, accounts=9, proxies=3, sessions=3):
        farm, fl, clock = make(sessions=sessions, accounts=accounts)
        fl.set_proxy_pool({"proxies": [f"9.9.9.{i}:80" for i in range(proxies)]})
        return farm, fl

    def test_auto_group_blocks_and_proxy_follow(self):
        farm, fl = self.setup(accounts=10, proxies=5)
        self.assertIn("error", fl.auto_group({"unit": 2}))
        r = fl.auto_group({"unit": 3})
        self.assertEqual(r["created"], 3)                       # 10 accounts -> 3 trios, 5 proxies -> block of 3
        self.assertEqual((r["leftAccounts"], r["leftProxies"]), (1, 2))
        st = fl.public_state("manage")
        self.assertEqual({g["bundle"] for g in st["groups"]}, {1})
        self.assertTrue(all(m["proxy"] for m in st["roster"][:9]))
        self.assertNotIn(st["roster"][9]["proxy"], st["proxyPool"])
        self.assertIn("error", fl.roster_action({"login": "user0@mail.com", "action": "set_proxy", "proxy": "9.9.9.4:80"}))

    def test_group_mode_seats_only_groups(self):
        farm, fl = self.setup(accounts=10, proxies=3)
        fl.auto_group({"unit": 1})
        seated = {m for s in fl.f["slots"].values() for m in s["members"] if m}
        self.assertEqual(len(seated), 9)
        self.assertNotIn("user9@mail.com", seated)

    def test_one_ban_retires_the_whole_session(self):
        farm, fl = self.setup(accounts=9, proxies=3)
        fl.auto_group({"unit": 1})
        hello(fl)
        farm.account_action({"id": "100", "action": "mark_banned"})
        fl.assign()
        st = fl.public_state("manage")
        dead = [g for g in st["groups"] if g["dead"]]
        self.assertEqual(len(dead), 1)
        self.assertIsNone(dead[0]["seat"])
        self.assertEqual(sum(1 for s in fl.f["slots"].values() if s["members"][0]), 2)

    def test_clear_and_views(self):
        farm, fl = self.setup()
        fl.auto_group({"unit": 1}); fl.group_action({"action": "clear"})
        self.assertFalse(fl.f["groupMode"])
        self.assertEqual(fl.public_state("manage")["roster"][0]["proxy"], "")
        main = fl.public_state("main")
        self.assertNotIn("roster", main); self.assertIn("pcCards", main)
        part = fl.public_state("part", 1)
        self.assertIn("span", part["slots"][0])


if __name__ == "__main__":
    unittest.main()
