"""Workers without a PC number (farm_worker.lua: PC_ID = -1): the server finds the PC from the seat of the account.
Run: python3 tests/farm/test_nopc.py"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from farm import FarmStore
from fleet import Fleet


class Clock:
    def __init__(self, t=1_700_000_000_000):
        self.t = t

    def __call__(self):
        return self.t


def make():
    """Two PCs: PC 1 has 2 seats (accounts 0-5), PC 2 has 1 seat (accounts 6-8); every account has a Violet profile 100+i; account 9 has no seat."""
    clock = Clock()
    farm = FarmStore(None, clock=clock)
    fl = Fleet(farm)
    clock.t += 6 * 60_000                                   # (past the grace after a server start: see BOOT_GRACE_MS)
    fl.set_pc({"pc": 1, "sessions": 2})
    fl.set_pc({"pc": 2, "sessions": 1})
    fl.import_roster({"accounts": [{"id": f"user{i}@mail.com"} for i in range(10)]})
    profs = [{"id": 100 + i, "name": f"user{i}@mail.com", "running": False} for i in range(10)]
    fl.hello({"pc": 1, "role": "tower", "current": 999, "profiles": profs, "proxies": [], "classes": ["Hero"], "stage": "LOGIN", "ctl": 4})
    return farm, fl, clock, profs


class Placement(unittest.TestCase):
    def test_a_worker_without_a_number_is_placed_by_its_seat(self):
        farm, fl, clock, _ = make()
        for pid, pc in ((100, 1), (105, 1), (106, 2), (108, 2)):
            fl.hello({"current": pid, "stage": "LOGIN", "classes": ["Hero"], "ctl": 4, "role": "worker"})
            self.assertEqual(farm.s["accounts"][str(pid)]["pc"], pc, pid)
        fl.report({"event": "heartbeat", "account": 106, "stage": "FIELD", "level": 2, "charName": "C6", "ctl": 4, "role": "worker"})
        self.assertEqual(farm.s["accounts"]["106"]["pc"], 2)
        self.assertEqual(fl.f["pcs"]["2"]["lastSeen"], clock.t)                      # the PC shows as alive through its workers

    def test_an_account_without_a_seat_is_on_no_pc_and_nothing_breaks(self):
        farm, fl, _, _ = make()
        r = fl.hello({"current": 109, "stage": "LOGIN", "classes": ["Hero"], "ctl": 4, "role": "worker"})
        self.assertNotIn("pc", farm.s["accounts"]["109"])
        self.assertEqual(r["ops"], [])
        self.assertEqual(r["cmd"]["action"], "finish")                                # (not seated: closes, like before)
        self.assertEqual(r["cmd"]["reason"], "not_seated")
        r = fl.report({"event": "heartbeat", "account": 109, "stage": "FIELD", "ctl": 4, "role": "worker"})
        self.assertEqual(r["ops"], [])

    def test_workers_without_a_number_never_get_ops_but_the_tower_and_numbered_workers_do(self):
        farm, fl, _, _ = make()
        fl._ops = lambda pc, trusted=True, ctl=False: [{"op": "x", "pc": pc}]
        self.assertEqual(fl.hello({"current": 100, "stage": "LOGIN", "classes": ["Hero"], "ctl": 4, "role": "worker"})["ops"], [])
        self.assertEqual(fl.report({"event": "heartbeat", "account": 100, "stage": "FIELD", "ctl": 4, "role": "worker"})["ops"], [])
        self.assertEqual(fl.hello({"pc": 1, "role": "tower", "current": 999, "profiles": [], "stage": "FIELD", "ctl": 4})["ops"], [{"op": "x", "pc": 1}])
        self.assertEqual(fl.report({"pc": 1, "role": "tower", "event": "heartbeat", "account": 999, "stage": "FIELD", "ctl": 4})["ops"], [{"op": "x", "pc": 1}])
        self.assertEqual(fl.report({"pc": 2, "event": "heartbeat", "account": 106, "stage": "FIELD", "ctl": 3})["ops"], [{"op": "x", "pc": 2}])   # an older worker with its number

    def test_a_given_number_still_wins_and_is_validated(self):
        farm, fl, _, _ = make()
        fl.report({"pc": 2, "event": "heartbeat", "account": 100, "stage": "FIELD", "ctl": 3})
        self.assertEqual(farm.s["accounts"]["100"]["pc"], 2)
        with self.assertRaises(ValueError):
            fl.report({"pc": 1000, "event": "heartbeat", "account": 100})
        with self.assertRaises(ValueError):
            fl.hello({"stage": "LOGIN"})

    def test_when_the_seat_goes_away_the_last_pc_is_kept(self):
        farm, fl, clock, _ = make()
        fl.report({"event": "heartbeat", "account": 106, "stage": "FIELD", "ctl": 4, "role": "worker"})
        fl.set_pc({"pc": 2, "action": "delete"})                                      # PC 2 is removed: its seats disappear
        clock.t += 60_000
        fl.report({"event": "heartbeat", "account": 106, "stage": "FIELD", "ctl": 4, "role": "worker"})
        self.assertEqual(farm.s["accounts"]["106"].get("pc"), 2)                      # (kept, shown; the PC itself is gone from the list)
        self.assertNotIn("2", fl.f["pcs"])

    def test_a_new_profile_link_is_picked_up_within_seconds(self):
        farm, fl, clock, profs = make()
        fl.f["roster"]["user3@mail.com"]["profileId"] = None
        fl._pid_login = None
        fl.hello({"current": 103, "stage": "LOGIN", "classes": ["Hero"], "ctl": 4, "role": "worker"})
        fl.f["roster"]["user3@mail.com"]["profileId"] = 103
        clock.t += 11_000                                                             # the map is rebuilt at most every 10 s
        self.assertEqual(fl._pc_of_account(103), 1)


class WhyClosed(unittest.TestCase):
    def test_the_event_log_says_why_a_game_is_closed_once_per_half_hour(self):
        farm, fl, clock, _ = make()
        for _ in range(3):
            r = fl.hello({"current": 109, "stage": "LOGIN", "classes": ["Hero"], "ctl": 4, "role": "worker"})
            self.assertEqual(r["cmd"]["reason"], "not_seated")
        ev = [e for e in farm.s["events"] if e["msg"].startswith("종료 명령")]
        self.assertEqual(len(ev), 1)
        self.assertEqual((ev[0]["account"], "자리가 없어요" in ev[0]["msg"]), ("user9@mail.com", True))
        clock.t += 31 * 60_000
        fl.report({"event": "heartbeat", "account": 109, "stage": "FIELD", "ctl": 4, "role": "worker"})
        self.assertEqual(len([e for e in farm.s["events"] if e["msg"].startswith("종료 명령")]), 2)


class TowerIsNoAccount(unittest.TestCase):
    def test_the_tower_profile_is_unlinked_and_never_told_to_close(self):
        farm, fl, _, _ = make()
        self.assertEqual(fl.f["roster"]["user5@mail.com"]["profileId"], 105)             # (its profile name is that account's login: linked)
        r = fl.hello({"pc": 1, "role": "tower", "current": 105, "stage": "FIELD", "classes": ["Hero"], "ctl": 4})
        self.assertEqual(r["cmd"], {"action": "idle", "reason": "tower"})
        self.assertIsNone(fl.f["roster"]["user5@mail.com"]["profileId"])                 # not an account any more
        self.assertEqual(fl.f["towerPids"], [999, 105])
        r = fl.report({"pc": 1, "role": "tower", "event": "heartbeat", "account": 105, "stage": "FIELD", "level": 30, "ctl": 4})
        self.assertEqual(r["cmd"]["reason"], "tower")
        fl.hello({"pc": 1, "role": "tower", "current": 105, "stage": "FIELD", "classes": ["Hero"], "ctl": 4})
        self.assertEqual(fl.f["towerPids"], [999, 105])                                  # (once)

    def test_a_masked_name_cannot_link_the_tower_to_an_account_either(self):
        farm, fl, _, profs = make()
        profs2 = [p for p in profs if p["id"] != 103] + [{"id": 777, "name": "us***@mail.com", "running": False}]
        fl.f["roster"]["user3@mail.com"]["profileId"] = None
        fl.hello({"pc": 1, "role": "tower", "current": 777, "profiles": profs2, "proxies": [], "stage": "FIELD", "classes": ["Hero"], "ctl": 4})
        self.assertNotEqual(fl.f["roster"]["user3@mail.com"].get("profileId"), 777)

    def test_a_worker_file_started_in_that_profile_makes_it_an_account_again(self):
        farm, fl, _, _ = make()
        fl.hello({"pc": 1, "role": "tower", "current": 105, "stage": "FIELD", "classes": ["Hero"], "ctl": 4})
        fl.hello({"current": 105, "role": "worker", "stage": "LOGIN", "classes": ["Hero"], "ctl": 4})
        self.assertEqual(fl.f["towerPids"], [999])
        fl.hello({"pc": 1, "role": "tower", "current": 999, "profiles": [{"id": 100 + i, "name": f"user{i}@mail.com", "running": False} for i in range(10)], "proxies": [], "stage": "FIELD", "classes": ["Hero"], "ctl": 4})
        self.assertEqual(fl.f["roster"]["user5@mail.com"]["profileId"], 105)



class ManualHold(unittest.TestCase):
    def test_while_on_no_game_is_told_to_close_and_it_ends_by_itself(self):
        farm, fl, clock, _ = make()
        w = {"current": 109, "stage": "LOGIN", "classes": ["Hero"], "ctl": 4, "role": "worker"}
        self.assertEqual(fl.hello(w)["cmd"]["action"], "finish")
        self.assertEqual(fl.hold_set({"minutes": 30})["hold"], 30 * 60_000)
        self.assertEqual(fl.hello(w)["cmd"], {"action": "idle", "reason": "hold"})
        clock.t += 31 * 60_000
        self.assertEqual(fl.hello(w)["cmd"]["action"], "finish")

    def test_off_and_bad_values_and_the_mass_stop_still_closes(self):
        farm, fl, clock, _ = make()
        w = {"current": 109, "stage": "LOGIN", "classes": ["Hero"], "ctl": 4, "role": "worker"}
        for bad in (361, -1, "x", True, None):
            self.assertEqual(fl.hold_set({"minutes": bad}), {"error": "bad minutes"})
        fl.hold_set({"minutes": 30})
        fl.f["halt"]["on"] = True
        self.assertEqual(fl.hello(w)["cmd"]["reason"], "halt")
        fl.f["halt"]["on"] = False
        self.assertEqual(fl.hold_set({"minutes": 0})["hold"], 0)
        self.assertEqual(fl.hello(w)["cmd"]["action"], "finish")



class LaunchRoundRobin(unittest.TestCase):
    def test_clicks_are_dealt_round_the_pcs_and_the_first_pc_moves_on(self):
        import fleet as F
        farm, fl, clock, _ = make()
        fl.set_pc({"pc": 1, "sessions": 6})                        # PC 1 has many seats, PC 2 one: PC 1 must not take every click
        fl._launch_ready = lambda *a: True
        clock.t += 5 * 60_000
        seen, firsts = [], set()
        for _ in range(40):
            for k in fl.f["pcs"]:
                fl.f["pcs"][k]["web"] = clock.t
            got = fl.web_launch()
            per = {}
            for g in got:
                per[g["pc"]] = per.get(g["pc"], 0) + 1
            self.assertLessEqual(max(per.values(), default=0), F.WEB_LAUNCH_PER_PC)
            self.assertLessEqual(len(got), F.WEB_LAUNCH_MAX)
            if len(per) > 1:
                firsts.add(got[0]["pc"])
                self.assertNotEqual(got[0]["pc"], got[1]["pc"])    # PC a, PC b, ... : not one PC first
            seen += got
            clock.t += 30 * 60_000
        self.assertEqual({g["pc"] for g in seen}, {1, 2})
        self.assertEqual(firsts, {1, 2})

    def test_one_pc_gets_several_clicks_in_one_report(self):
        farm, fl, clock, _ = make()
        fl.set_pc({"pc": 1, "sessions": 6})
        fl._launch_ready = lambda *a: True
        most = 0
        for _ in range(40):
            clock.t += 30 * 60_000
            fl.f["pcs"]["1"]["web"] = clock.t
            most = max(most, len([g for g in fl.web_launch() if g["pc"] == 1]))
        self.assertGreater(most, 1)



class LaunchAnyProfile(unittest.TestCase):
    def test_an_existing_profile_is_handed_to_the_agent_for_the_named_pc(self):
        farm, fl, clock, profs = make()
        fl.hello({"pc": 1, "role": "tower", "current": 999, "profiles": profs + [{"id": 500, "name": "타워", "running": False}], "proxies": [], "classes": ["Hero"], "stage": "LOGIN", "ctl": 4})
        self.assertEqual(fl.force_set({"profiles": [500], "pc": 7}), {"error": "unknown pc"})
        r = fl.force_set({"profiles": [500, 109, 424242], "pc": 2})
        self.assertEqual((r["queued"], r["skipped"]), (2, ["424242"]))
        got = fl._take_forced()
        self.assertEqual([(x["pc"], x["profile"]) for x in got], [(2, "타워"), (2, "user9@mail.com")])
        self.assertEqual(fl.force_set({"profiles": [500], "pc": 2})["queued"], 1)
        self.assertEqual(fl.force_set({"profiles": [500], "pc": 2})["queued"], 0)      # already waiting for the agent
        fl.f["halt"]["on"] = True
        self.assertEqual(fl.force_set({"profiles": [500], "pc": 2}), {"error": "halt"})


class UnloadIsLogged(unittest.TestCase):
    def test_the_event_log_says_why_the_script_stopped(self):
        farm, fl, clock, _ = make()
        fl.hello({"current": 100, "stage": "FIELD", "classes": ["Hero"], "ctl": 4, "role": "worker"})
        fl.report({"event": "unload", "reason": "disabled", "profile": "Thief", "account": 100, "ctl": 4, "role": "worker"})
        msg = farm.s["events"][-1]["msg"]
        self.assertIn("루아 중단", msg); self.assertIn("Thief", msg)



class NewRunHours(unittest.TestCase):
    def test_a_new_run_takes_what_the_ready_waiting_group_mates_leave(self):
        farm, fl, clock, profs = make()
        for pid in (100, 101, 102):
            fl.hello({"current": pid, "stage": "LOGIN", "classes": [], "ctl": 9, "role": "worker"})
        A = farm.s["accounts"]
        A["101"]["state"] = A["102"]["state"] = "WAIT"
        H = 3600_000
        cap = fl._day_cap(A["100"], "user0@mail.com", clock.t)
        self.assertEqual(cap, 16 * H)                                     # 24 h - two WAIT days (1-4 h each), up to newDayMaxHours
        A["101"]["state"] = "ON"
        cap = fl._day_cap(A["100"], "user0@mail.com", clock.t)
        w = fl._wait_cap("user2@mail.com", clock.t)
        self.assertEqual(cap, 24 * H - 8 * H - w)                         # a READY mate keeps its 8 h
        A["101"]["state"] = A["102"]["state"] = "ON"
        self.assertEqual(fl._day_cap(A["100"], "user0@mail.com", clock.t), 8 * H)    # never below 8 h
        A["101"]["state"] = "COMPLETE"
        self.assertEqual(fl._day_cap(A["100"], "user0@mail.com", clock.t), 16 * H)   # a COMPLETE mate does not play
        self.assertFalse(fl._can_play("user1@mail.com", clock.t))


class HeldGame(unittest.TestCase):
    def test_a_game_that_is_no_dashboard_account_is_listed_and_the_hold_survives_a_restart(self):
        import json
        farm, fl, clock, profs = make()
        fl.hello({"pc": 1, "role": "tower", "current": 999, "profiles": profs, "proxies": [], "classes": ["Hero"], "stage": "FIELD", "ctl": 4, "ch": 37, "map": 10003004, "charName": "Tower"})
        fl.farm.s["accounts"]["700"] = dict(fl.farm.s["accounts"]["100"], id="700", name="클레")     # a Violet profile that is not in the roster
        hb = {"event": "heartbeat", "account": 700, "stage": "FIELD", "level": 30, "charName": "IWantCrepe", "ch": 37, "map": 10003004, "ctl": 4, "role": "worker"}
        fl.hold_set({"minutes": 30})
        fl.report(dict(hb))
        self.assertEqual(fl._where["700"]["char"], "IWantCrepe")                     # a game that is no dashboard account is still seen
        self.assertEqual(fl.report(dict(hb))["cmd"], {"action": "idle", "reason": "hold"})
        self.assertFalse(hasattr(fl, "tradetest_set"))                               # the trade-window test is gone (not possible on Classic)
        farm2 = FarmStore(None, clock=clock); farm2.s = json.loads(json.dumps(farm.s))
        fl2 = Fleet(farm2)                                                            # a redeploy
        self.assertGreater(fl2._hold_left(clock.t), 20 * 60_000)

    def test_right_after_a_server_start_a_game_without_a_seat_is_not_closed(self):
        farm, fl, clock, _ = make()
        fl._boot = clock.t                                                            # the server started just now
        w = {"current": 109, "stage": "LOGIN", "classes": ["Hero"], "ctl": 4, "role": "worker"}
        self.assertEqual(fl.hello(w)["cmd"], {"action": "idle", "reason": "boot"})
        clock.t += 6 * 60_000
        self.assertEqual(fl.hello(w)["cmd"]["action"], "finish")



if __name__ == "__main__":
    unittest.main()
