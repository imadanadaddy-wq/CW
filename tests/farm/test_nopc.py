"""Workers without a PC number (farm_worker.lua: PC_ID = -1): the server finds the PC from the seat of the account.
Run: python3 tests/farm/test_nopc.py"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from farm import FarmStore
from fleet import Fleet
from test_gather import Clock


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


class HeldGameGathers(unittest.TestCase):
    def test_a_game_kept_on_by_the_manual_hold_is_a_gather_target(self):
        farm, fl, clock, _ = make()
        fl.hello({"current": 109, "stage": "FIELD", "classes": ["Hero"], "ctl": 4, "role": "worker"})
        hb = {"event": "heartbeat", "account": 109, "stage": "FIELD", "level": 30, "charName": "T", "ch": 3, "map": 100, "ctl": 4, "role": "worker"}
        fl.gather_set({"action": "start", "channel": 5, "map": 200})
        clock.t += 2 * 60_000
        self.assertEqual(fl.report(dict(hb))["cmd"]["action"], "finish")              # no seat, no hold: closes as before
        fl.hold_set({"minutes": 30})
        cmd = fl.report(dict(hb))["cmd"]
        self.assertEqual((cmd["action"], cmd["channel"], cmd["map"]), ("gather", 5, 200))
        fl.gather_set({"action": "release"})
        self.assertEqual(fl.report(dict(hb))["cmd"], {"action": "idle", "reason": "hold"})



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
        row = next(w for w in fl._gather_view(clock.t)["workers"] if w["login"] == "클레")
        self.assertEqual(row["aid"], "700")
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



class DropTransfer(unittest.TestCase):
    def setup(self):
        farm, fl, clock, profs = make()
        tw = {"pc": 1, "role": "tower", "current": 999, "event": "heartbeat", "account": 999, "stage": "FIELD", "ctl": 5, "ch": 37, "map": 10003004, "charName": "Tower", "x": 512, "y": 88}
        fl.hello(dict(tw, profiles=profs, proxies=[], classes=["Hero"]))
        fl.farm.s["accounts"]["700"] = dict(fl.farm.s["accounts"]["100"], id="700", name="클레")
        hb = {"event": "heartbeat", "account": 700, "stage": "FIELD", "level": 30, "charName": "IWantCrepe", "ch": 37, "map": 10003004, "x": 300, "y": 88, "ctl": 5, "role": "worker"}
        fl.hold_set({"minutes": 30})
        fl.report(dict(hb))
        return farm, fl, clock, tw, hb

    def test_start_command_progress_and_end(self):
        farm, fl, clock, tw, hb = self.setup()
        for bad in ([], ["x"], [0], list(range(1, 62)), None):
            self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": bad}), {"error": "bad items"})
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "nope", "items": [4000000]}), {"error": "no such account"})
        self.assertNotIn("loot", fl.report(dict(tw)))
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": [4000000, 4000000, 4000016]}), {"ok": True})
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": [1]}), {"error": "busy"})
        cmd = fl.report(dict(hb))["cmd"]
        self.assertEqual((cmd["action"], cmd["items"], cmd["x"], cmd["y"], cmd["ch"], cmd["map"]), ("dropxfer", [4000000, 4000016], 512, 88, 37, 10003004))
        self.assertEqual(cmd["allow"], ["IWantCrepe", "Tower"])                       # our own characters: nobody else may be on the map
        self.assertTrue(fl.report(dict(tw))["loot"])                                  # the tower is told to pick up
        fl.report(dict(hb, xfer={"id": cmd["id"], "st": "dropping", "n": 120, "drops": 1}))
        v = fl._gather_view(clock.t)["xfer"]
        self.assertEqual((v["on"], v["st"], v["n"], v["drops"]), (True, "dropping", 120, 1))
        fl.report(dict(hb, xfer={"id": cmd["id"], "st": "done", "n": 150, "drops": 2}))
        v = fl._gather_view(clock.t)["xfer"]
        self.assertEqual((v["on"], v["st"], v["n"]), (False, "done", 150))
        self.assertEqual(fl.report(dict(hb))["cmd"], {"action": "idle", "reason": "hold"})
        self.assertTrue(fl.report(dict(tw))["loot"])                                  # a little longer: the last drops lie on the ground
        clock.t += 25_000
        self.assertNotIn("loot", fl.report(dict(tw)))

    def test_old_scripts_another_map_stop_and_a_silent_tower(self):
        farm, fl, clock, tw, hb = self.setup()
        fl.report(dict(hb, map=999))
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": [1]}), {"error": "not_same_map"})
        fl.report(dict(hb))
        old_tw = {k: v for k, v in tw.items() if k not in ("x", "y")}
        fl.report(old_tw)
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": [1]}), {"error": "tower_old"})
        fl.report(dict(tw))
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": [1]}), {"ok": True})
        self.assertEqual(fl.report(dict(hb, ctl=4))["cmd"]["action"], "idle")         # an older worker script does not know the action
        self.assertEqual(fl._gather_view(clock.t)["xfer"]["st"], "old")
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": [1]}), {"ok": True})
        clock.t += 60_000                                                             # the tower stopped reporting
        fl.report(dict(hb)); clock.t += 1
        self.assertEqual(fl.report(dict(hb))["cmd"]["action"], "idle")                # nothing is dropped where nobody picks it up
        self.assertEqual(fl._gather_view(clock.t)["xfer"]["why"], "tower")
        fl.xfer_set({"action": "stop"})
        self.assertEqual(fl._gather_view(clock.t)["xfer"]["st"], "stopped")


    def test_batch_goes_through_the_workers_on_the_tower_map_one_by_one(self):
        farm, fl, clock, tw, hb = self.setup()
        fl.farm.s["accounts"]["701"] = dict(fl.farm.s["accounts"]["100"], id="701", name="두번째")
        fl.farm.s["accounts"]["702"] = dict(fl.farm.s["accounts"]["100"], id="702", name="딴맵")
        hb2 = dict(hb, account=701, charName="Second")
        fl.report(dict(hb2)); fl.report(dict(hb, account=702, charName="Far", map=1))
        fl.f["items"]["watch"] = [2040002, 2044701]
        r = fl.xfer_set({"action": "batch"})
        self.assertEqual(r, {"ok": True, "workers": 2})                        # the one on another map is not taken
        self.assertEqual(fl.xfer_set({"action": "batch"}), {"error": "busy"})
        cmd = fl.report(dict(hb))["cmd"]
        self.assertEqual((cmd["action"], cmd["items"]), ("dropxfer", [2040002, 2044701]))   # the watched items of 보유 현황
        self.assertEqual(fl.report(dict(hb2))["cmd"]["action"], "idle")        # the second one waits its turn
        fl.report(dict(hb, xfer={"id": cmd["id"], "st": "done", "n": 9, "drops": 2}))
        cmd2 = fl.report(dict(hb2))["cmd"]
        self.assertEqual(cmd2["action"], "dropxfer")
        fl.report(dict(hb2, xfer={"id": cmd2["id"], "st": "done", "n": 4, "drops": 1}))
        b = fl._gather_view(clock.t)["xfer"]["batch"]
        self.assertEqual((b["on"], b["total"], b["done"], b["moved"]), (False, 2, 2, 13))
        self.assertEqual(fl.xfer_set({"action": "batch", "items": ["x"]}), {"error": "bad items"})

    def test_batch_skips_a_worker_that_left_and_a_silent_one_times_out(self):
        farm, fl, clock, tw, hb = self.setup()
        fl.farm.s["accounts"]["701"] = dict(fl.farm.s["accounts"]["100"], id="701", name="두번째")
        fl.report(dict(hb, account=701, charName="Second"))
        fl.f["items"]["watch"] = [2040002]
        fl.xfer_set({"action": "batch"})
        fl.report(dict(hb, account=701, charName="Second", map=5))             # the second walks away meanwhile
        clock.t += 11 * 60_000
        fl.report(dict(tw))
        b = fl._gather_view(clock.t)["xfer"]["batch"]
        self.assertEqual((b["on"], [r["st"] for r in b["res"]]), (False, ["timeout", "skipped"]))
        fl.xfer_set({"action": "stop"})

    def test_meso_goes_through_the_towers_shop_and_needs_the_new_script(self):
        farm, fl, clock, tw, hb = self.setup()
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "kind": "meso", "keep": "x"}), {"error": "bad keep"})
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "kind": "meso", "keep": 50000}), {"ok": True})
        self.assertEqual(fl.report(dict(hb))["cmd"]["action"], "idle")                 # ctl 5: knows no shopxfer
        self.assertEqual(fl._gather_view(clock.t)["xfer"]["st"], "old")
        fl.xfer_set({"action": "start", "aid": "700", "kind": "meso", "keep": 50000})
        cmd = fl.report(dict(hb, ctl=10))["cmd"]
        self.assertEqual((cmd["action"], cmd["target"], cmd["keep"], cmd["map"]), ("shopxfer", "Tower", 50000, 10003004))
        self.assertNotIn("loot", fl.report(dict(tw)))                                  # nothing lies on the ground: the tower does not loot
        fl.report(dict(hb, ctl=10, xfer={"id": cmd["id"], "st": "done", "n": 2_300_000, "drops": 3}))
        v = fl._gather_view(clock.t)["xfer"]
        self.assertEqual((v["kind"], v["st"], v["n"], v["keep"]), ("meso", "done", 2_300_000, 50000))

    def test_batch_meso_only_takes_complete_accounts_when_asked(self):
        farm, fl, clock, tw, hb = self.setup()
        fl.farm.s["accounts"]["701"] = dict(fl.farm.s["accounts"]["100"], id="701", name="완료", state="COMPLETE")
        fl.report(dict(hb, account=701, charName="Done", ctl=10))
        self.assertEqual(fl.xfer_set({"action": "batch", "kind": "meso", "only": "complete"}), {"ok": True, "workers": 1})
        cmd = fl.report(dict(hb, account=701, charName="Done", ctl=10))["cmd"]
        self.assertEqual(cmd["action"], "shopxfer")
        self.assertEqual(fl.report(dict(hb, ctl=10))["cmd"]["action"], "idle")         # 700 is not COMPLETE: not in the batch

    def test_items_only_meso_cannot_be_dropped(self):
        farm, fl, clock, tw, hb = self.setup()
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": [], "meso": True, "keep": 5000}), {"error": "bad items"})   # no SDK function drops meso
        self.assertEqual(fl.xfer_set({"action": "start", "aid": "700", "items": [4000000], "meso": True}), {"ok": True})
        cmd = fl.report(dict(hb))["cmd"]
        self.assertEqual(cmd["action"], "dropxfer")
        self.assertFalse({"meso", "unit", "keep"} & set(cmd))
        self.assertFalse({"meso", "m", "dump", "step"} & set(fl._gather_view(clock.t)["xfer"]))
        self.assertNotIn("tradetest", fl._gather_view(clock.t))


if __name__ == "__main__":
    unittest.main()
