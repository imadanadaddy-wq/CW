"""Farm brain unit tests with a fake clock. Run: python -m unittest discover -s tests/farm -t ."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from farm import FarmStore  # noqa: E402

H = 3_600_000
ACCOUNTS = [{"id": 1, "name": "a1"}, {"id": 2, "name": "a2"}]
GMS = ["Hero", "Bishop", "Bowmaster"]         # what Violet's Auto Char panel lists: not used any more
from farm import CLASSES


class FarmCycleTest(unittest.TestCase):
    def setUp(self):
        self.t = 1_700_000_000_000
        self.store = FarmStore(None, clock=lambda: self.t)

    def hello(self, current, **extra):
        return self.store.hello({"accounts": ACCOUNTS, "classes": GMS, "current": current, "stage": "LOGIN", **extra})["cmd"]

    def report(self, account, event, **kw):
        return self.store.report({"account": account, "event": event, **kw})["cmd"]

    def test_full_cycle(self):
        s = self.store.s
        cmd = self.hello(1)
        self.assertEqual(cmd["action"], "level")
        self.assertTrue(cmd["needCreate"])
        self.assertEqual(CLASSES, ["전사", "씨프", "어쌔신", "궁수"])    # Classic World: the owner's four jobs, whatever Violet's panel lists
        self.assertEqual((s["classes"], s["settings"]["excluded"]), (CLASSES, []))
        self.assertIn(cmd["class"], CLASSES)
        self.assertEqual(cmd["profile"], cmd["class"])                 # without a mapping the settings profile carries the job's name

        self.report(1, "char_created", charName="X1", **{"class": cmd["class"]})
        self.assertEqual(self.report(1, "heartbeat", level=14, charName="X1", stage="FIELD")["action"], "level")
        cmd = self.report(1, "heartbeat", level=15, charName="X1", stage="FIELD")
        self.assertEqual(s["accounts"]["1"]["state"], "WAIT")
        self.assertEqual(cmd, {"action": "switch", "to": {"id": "2", "name": "a2"}, "proxyId": None})
        a1 = s["accounts"]["1"]
        self.assertEqual(a1["waitUntil"] - a1["waitSince"], 72 * H)

        self.hello(2, stage="FIELD")
        self.report(2, "char_created", charName="Y1", **{"class": "Hero"})
        self.report(2, "heartbeat", level=200, charName="OTHER", stage="FIELD")
        self.assertEqual(s["accounts"]["2"]["state"], "NEW")          # another character's level is ignored
        cmd = self.report(2, "heartbeat", level=15, charName="Y1", stage="FIELD")
        self.assertEqual(cmd["action"], "rest")                       # everything WAIT -> rest-run phase
        self.assertTrue(60 <= (cmd["runUntil"] - self.t) / 60_000 <= 180)

        self.t = cmd["runUntil"] + 1000
        cmd = self.report(2, "heartbeat", level=30, charName="Y1", stage="FIELD")
        self.assertEqual((cmd["action"], cmd["to"]["id"]), ("switch", "1"))
        cmd = self.hello(1, stage="FIELD")
        self.assertEqual(cmd["action"], "rest")
        self.t = cmd["runUntil"] + 1000
        self.assertEqual(self.report(1, "heartbeat", level=40, charName="X1", stage="FIELD")["action"], "finish")

        self.t += 80 * H                                              # 72h passed -> ON -> new cycle
        cmd = self.store.decide(1)
        self.assertEqual(s["accounts"]["1"]["state"], "ON")
        self.assertEqual(cmd["action"], "level")
        self.assertTrue(cmd["needCreate"])

    def test_errors_isolate_accounts(self):
        self.hello(1)
        self.report(1, "error", code="no_slot", msg="no empty character slot")
        self.assertEqual(self.store.s["accounts"]["1"]["state"], "COMPLETE")      # no slot left: the account is done, not an error
        for _ in range(3):
            self.report(2, "error", code="switch_character", msg="x")
        self.assertEqual(self.store.s["accounts"]["2"]["state"], "ERROR")
        self.assertEqual(self.store.decide(2)["action"], "finish")

    def test_creation_and_leveling_profiles_are_separate(self):
        self.hello(1)
        cmd = self.store.decide(1)
        cls = cmd["class"]
        self.assertTrue(cmd["needCreate"])
        self.assertEqual((cmd["createProfile"], cmd["profile"]), (f"생성-{cls}", cls))     # defaults
        self.store.update_settings({"createMap": {cls: "생성 STR"}, "profileMap": {cls: "육성 A"}})
        cmd = self.store.decide(1)
        self.assertEqual((cmd["createProfile"], cmd["profile"]), ("생성 STR", "육성 A"))

    def test_jobs_follow_the_profiles_that_exist_in_violet(self):
        self.hello(1)
        st = self.store.s
        st["profiles"] = ["워커", "생성-어쌔신", "어쌔신", "궁수"]
        for _ in range(8):
            self.assertEqual(self.store._choose_class(), "어쌔신")                   # the only job with a creation profile
        a = st["accounts"]["1"]
        a.update(activity="leveling", needCreate=True, charName=None, **{"class": "궁수"})
        cmd = self.store._level_cmd(a)
        self.assertEqual((cmd["class"], cmd["createProfile"], cmd["profile"]), ("어쌔신", "생성-어쌔신", "어쌔신"))   # not made yet: re-picked
        a.update(needCreate=False, charName="Kim", **{"class": "궁수"})
        self.assertEqual(self.store._level_cmd(a)["class"], "궁수")                  # a made character keeps its job
        st["profiles"] = []
        self.assertIn(self.store._choose_class(), ["전사", "씨프", "어쌔신", "궁수"])    # no list yet: every job

    def test_a_deleted_character_is_made_again(self):
        self.hello(1)
        a = self.store.s["accounts"]["1"]
        a.update(charName="Gone", needCreate=False, mainChar="Gone", activity="leveling")
        self.report(1, "char_missing", charName="Other")                     # not its character: nothing changes
        self.assertEqual(a["charName"], "Gone")
        self.report(1, "char_missing", charName="gone")
        self.assertEqual((a["charName"], a["needCreate"], a["mainChar"]), (None, True, None))

    def test_test_transitions_skip_the_waiting(self):
        self.hello(1)
        a = self.store.s["accounts"]["1"]
        self.assertIn("error", self.store.account_action({"id": "1", "action": "test_target"}))     # no character yet
        a.update(state="NEW", charName="Kim", needCreate=False, activity="leveling", level=3, **{"class": "궁수"})
        self.assertTrue(self.store.account_action({"id": "1", "action": "test_target"})["ok"])
        self.assertEqual(a["state"], "WAIT")
        self.assertTrue(self.store.account_action({"id": "1", "action": "test_ready"})["ok"])
        self.assertEqual(a["state"], "ON")
        cmd = self.store.decide(1)                                                  # READY -> 21 run #1: a new character
        self.assertTrue(cmd["needCreate"] and a["run"]["n"] == 1)
        a.update(charName="Run1", needCreate=False)
        self.store.account_action({"id": "1", "action": "test_target"})
        self.assertEqual((a["runs"], a["needCreate"], a["state"]), (1, True, "ON"))           # -> run #2
        self.assertTrue(self.store.account_action({"id": "1", "action": "test_complete"})["ok"])
        self.assertEqual(a["state"], "COMPLETE")
        a.update(mainChar="Kim", mainClass="궁수", charName="Run2", lastRun={"n": 2})
        self.assertTrue(self.store.account_action({"id": "1", "action": "test_new_keep"})["ok"])      # NEW again on the first character
        self.assertEqual((a["state"], a["charName"], a["class"], a["needCreate"], a["runs"], a["mainChar"], a["lastRun"]),
                         ("NEW", "Kim", "궁수", False, 0, None, None))
        cmd = self.store.decide(1)
        self.assertEqual((cmd["action"], cmd["charName"], cmd["needCreate"]), ("level", "Kim", False))
        self.assertTrue(self.store.account_action({"id": "1", "action": "test_new"})["ok"])           # NEW again, a new first character
        self.assertEqual((a["state"], a["charName"], a["needCreate"]), ("NEW", None, True))
        self.assertIn("error", self.store.account_action({"id": "1", "action": "test_new_keep"}))     # nothing to keep now

    def test_dashboard_actions_and_settings(self):
        self.hello(1)
        self.store.account_action({"id": "2", "action": "mark_banned"})
        self.assertEqual(self.store.s["accounts"]["2"]["state"], "BANNED")
        self.store.account_action({"id": "2", "action": "set_proxy", "proxyId": 7})
        self.assertEqual(self.store.s["accounts"]["2"]["proxyId"], 7)
        self.store.update_settings({"targetLevel": 20, "restMinMinutes": 90, "restMaxMinutes": 30, "classMode": "fixed", "fixedClass": "궁수",
                                    "excluded": ["씨프", "Hero"], "profileMap": {"궁수": " Bowman 21 ", "전사": "", "Hero": "x", "씨프": 5}})
        st = self.store.s["settings"]
        self.assertEqual((st["targetLevel"], st["restMaxMinutes"], st["classMode"]), (20, 90, "fixed"))
        self.assertEqual((st["excluded"], st["profileMap"]), (["씨프"], {"궁수": "Bowman 21"}))      # only the four jobs; an empty choice = the job's own name
        self.store.account_action({"id": "1", "action": "reset"})
        cmd = self.store.decide(1)
        self.assertEqual((cmd["class"], cmd["profile"]), ("궁수", "Bowman 21"))
        self.store.update_settings({"fixedClass": "Hero"})                                           # not one of the four: no fixed job
        self.assertEqual(st["fixedClass"], "")

    def test_an_old_script_that_passes_the_job_as_a_class_does_not_break_the_account(self):
        self.hello(1)
        self.report(1, "error", code="bad_class", msg="create failed: unknown class")
        a = self.store.s["accounts"]["1"]
        self.assertEqual((a["state"], a["fails"]), ("NEW", 0))
        self.assertIn("v0.6.0", a["note"])
        self.report(1, "error", code="create_failed", msg="create failed: busy")                    # the new script's own failure counts as before
        self.assertEqual(a["fails"], 1)

    def test_state_survives_restart(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "farm_state.json")
        a = FarmStore(path, clock=lambda: self.t)
        a.hello({"accounts": ACCOUNTS, "classes": GMS, "current": 1})
        a.flush_now()
        b = FarmStore(path, clock=lambda: self.t)
        self.assertEqual(sorted(b.s["accounts"]), ["1", "2"])


class PersistTest(unittest.TestCase):
    def test_state_survives_restart_and_write_failure_is_reported(self):
        import tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "sub", "farm_state.json")
        a = FarmStore(path)
        self.assertIsNone(a.persist["writeError"])
        a.s["classes"] = ["Hero", "Cannoneer"]                       # a state saved while the list came from Violet's panel
        a.s["settings"].update(excluded=["Cannoneer", "씨프"], fixedClass="Hero", profileMap={"Hero": "x", "전사": "Warrior"})
        a.flush_now()
        b = FarmStore(path)
        self.assertTrue(b.persist["loaded"])
        self.assertEqual(b.s["classes"], CLASSES)
        self.assertEqual((b.s["settings"]["excluded"], b.s["settings"]["fixedClass"], b.s["settings"]["profileMap"]), (["씨프"], "", {"전사": "Warrior"}))
        bad = FarmStore("/proc/nope/farm_state.json")
        self.assertIsNotNone(bad.persist["writeError"])

class NameList(unittest.TestCase):
    """캐릭터 이름 목록: names in order, one held per creating account, gone for good when made or taken; counts only in the views."""
    def test_list_reserve_taken_made_release(self):
        store = FarmStore(None, minute_ms=1000, clock=lambda: 1_700_000_000_000)
        r = store.names_set({"text": "name,category,length\nBaddauv,monster,7\nBaedra,monster,6\nbaedra,npc,6\nx!,item,2\nBaegor,monster,6\nBaeth,monster,5"})
        self.assertEqual((r["added"], r["bad"], r["dup"], r["left"]), (4, 1, 1, 4))
        store.hello({"current": "1", "accounts": [{"id": "1", "name": "Kim"}, {"id": "2", "name": "Lee"}]})
        a, b = store.s["accounts"]["1"], store.s["accounts"]["2"]
        a.update(state="NEW", needCreate=True, activity="leveling", charName=None, enabled=True)
        b.update(state="NEW", needCreate=True, activity="leveling", charName=None, enabled=True)
        self.assertEqual(store._level_cmd(a)["newName"], "Baddauv")
        self.assertEqual(store._level_cmd(a)["newName"], "Baddauv")                    # held for that account
        self.assertEqual(store._level_cmd(b)["newName"], "Baedra")                     # the next one for another
        store.report({"account": "1", "event": "name_taken", "name": "Baddauv", "code": "0x7A"})
        self.assertEqual(store._level_cmd(a)["newName"], "Baegor")
        store.report({"account": "2", "event": "char_created", "charName": "Baedra"})
        self.assertNotIn("nameRes", b)
        v = store.public_state()["names"]
        self.assertEqual((v["left"], v["held"], v["used"], v["taken"]), (1, 1, 1, 1))
        self.assertNotIn("pool", store.public_state()["names"])
        a["needCreate"] = False                                                        # not needed any more: back to the front
        store._level_cmd(a)
        self.assertEqual(store.s["names"]["pool"], ["Baegor", "Baeth"])
        r = store.names_set({"text": "Baddauv\nBaedra\nNewOne"})                      # made / taken names never come back
        self.assertEqual((r["added"], r["dup"]), (1, 2))
        self.assertEqual(store.names_set({"text": "Zed1", "mode": "replace"})["left"], 1)


class TwentyOneRunTest(unittest.TestCase):
    """READY (ON) account: new character, class picked by the server once and pinned for the whole run, main untouched."""

    def setUp(self):
        self.t = 1_700_000_000_000
        self.store = FarmStore(None, clock=lambda: self.t)
        self.store.hello({"accounts": [{"id": 1, "name": "a1"}], "classes": GMS, "current": 1, "stage": "LOGIN"})
        self.store.report({"account": 1, "event": "char_created", "charName": "MAIN", "class": "전사"})
        self.store.report({"account": 1, "event": "heartbeat", "level": 15, "charName": "MAIN", "stage": "FIELD"})

    def rep(self, event, **kw):
        return self.store.report({"account": 1, "event": event, **kw})["cmd"]

    def to_ready(self):
        a = self.store.s["accounts"]["1"]
        self.assertEqual(a["state"], "WAIT")
        self.t += 73 * H
        return a, self.rep("heartbeat", level=15, charName="MAIN", stage="FIELD")

    def test_three_runs_slot2_slot3_then_the_first_character_then_complete(self):
        a, cmd = self.to_ready()
        self.assertEqual((a["state"], a["mainChar"], a["mainClass"]), ("ON", "MAIN", "전사"))
        self.assertEqual((cmd["action"], cmd["target"], cmd["needCreate"], cmd["quests"]), ("level", 20, True, []))
        self.assertIn(cmd["class"], CLASSES)
        pinned = cmd["class"]
        self.rep("char_created", charName="ALT1", **{"class": "궁수" if pinned != "궁수" else "전사"})
        self.assertEqual(a["class"], pinned)                                       # a different class report cannot move the run
        self.assertEqual(self.rep("heartbeat", level=19, charName="ALT1", stage="FIELD")["target"], 20)
        self.rep("heartbeat", level=300, charName="MAIN", stage="FIELD")           # another character's level never ends the run
        self.assertEqual(a["run"]["n"], 1)
        cmd = self.rep("heartbeat", level=22, charName="ALT1", stage="FIELD")      # run 1 (slot 2) done -> run 2 starts by itself
        self.assertEqual((a["runs"], a["run"]["n"], cmd["needCreate"]), (1, 2, True))
        self.rep("char_created", charName="ALT2")
        cmd = self.rep("heartbeat", level=22, charName="ALT2", stage="FIELD")      # run 2 (slot 3) done -> run 3: the first character
        self.assertEqual((a["run"]["n"], a["run"].get("main"), cmd["needCreate"], cmd["charName"], cmd["class"]), (3, True, False, "MAIN", "전사"))
        self.assertEqual(self.rep("heartbeat", level=19, charName="MAIN", stage="FIELD")["action"], "level")
        cmd = self.rep("heartbeat", level=22, charName="MAIN", stage="FIELD")
        self.assertEqual((a["state"], a["runs"], a["mainDone"], a["run"]), ("COMPLETE", 3, True, None))
        self.assertNotEqual(cmd["action"], "level")                                # COMPLETE is not played

    def test_each_finished_run_leaves_a_statistic(self):
        st = self.store.s["stats"]
        self.assertEqual([(r["kind"], r["cls"]) for r in st], [("new", "전사")])        # the New run of setUp (MAIN, 전사) to 15
        a, cmd = self.to_ready()
        self.rep("char_created", charName="ALT1")
        self.store.note_meso(a, 1000)                                              # the first meso after the start = the start value
        self.t += 2 * H
        self.store.note_meso(a, 51000)
        self.rep("heartbeat", level=22, charName="ALT1", stage="FIELD")
        r = st[-1]
        self.assertEqual((r["kind"], r["cls"], r["n"], r["main"], r["meso0"], r["meso1"], r["t1"] - r["t0"]), ("r21", cmd["class"], 1, False, 1000, 51000, 2 * H))
        from fleet import Fleet
        v = Fleet(self.store)._stats_view()
        job = next(j for j in v["jobs"] if j["cls"] == cmd["class"])
        self.assertEqual((job["r21"]["n"], job["r21"]["mesoAvg"], v["total"]), (1, 50000, 2))

    def test_the_quests_have_to_be_completed_too(self):
        self.store.update_settings({"runQuests": [1001, "1002", "x", -5]})
        self.assertEqual(self.store.s["settings"]["runQuests"], [1001, 1002])
        a, cmd = self.to_ready()
        self.assertEqual(cmd["quests"], [1001, 1002])
        self.rep("char_created", charName="ALT1")
        self.rep("heartbeat", level=22, charName="ALT1", stage="FIELD", quests={"1001": 2, "1002": 1})
        self.assertEqual(a["run"]["n"], 1)                                         # 22 but one quest still in progress: keeps playing
        self.rep("heartbeat", level=23, charName="ALT1", stage="FIELD", quests={"1001": 2, "1002": 2})
        self.assertEqual((a["runs"], a["run"]["n"]), (1, 2))

    def test_complete_goes_back_to_ready_by_hand_and_starts_three_new_character_runs(self):
        self.store.update_settings({"runsPerAccount": 1})
        a, cmd = self.to_ready()
        self.assertIn("error", self.store.account_action({"id": 1, "action": "ready_again"}))   # only from COMPLETE
        self.assertEqual((cmd["needCreate"], cmd["charName"]), (False, "MAIN"))
        self.rep("heartbeat", level=22, charName="MAIN", stage="FIELD")            # (runsPerAccount 1: the only run is the first character)
        self.assertEqual(a["state"], "COMPLETE")
        self.store.update_settings({"runsPerAccount": 3})
        self.assertEqual(self.store.account_action({"id": 1, "action": "ready_again"}), {"ok": True})
        self.assertEqual((a["state"], a["runs"], a["mainChar"]), ("ON", 0, None))
        for n in (1, 2, 3):                                                        # the characters were deleted by hand: all three are new
            cmd = self.rep("heartbeat", level=1, charName="X", stage="FIELD")
            self.assertEqual((a["run"]["n"], cmd["needCreate"]), (n, True))
            self.rep("char_created", charName=f"N{n}")
            self.rep("heartbeat", level=22, charName=f"N{n}", stage="FIELD")
        self.assertEqual(a["state"], "COMPLETE")

    def test_an_old_holding_account_becomes_complete_and_old_settings_move_to_the_new_terms(self):
        import json
        self.store.s["accounts"]["1"].update(state="ON", runDone=True)
        self.store.s["settings"].update(runTarget=21, runsPerAccount=2, waitDayMinMinutes=120)
        self.store.s["settings"].pop("termsV")
        b = FarmStore(None, clock=lambda: self.t)
        data = json.loads(json.dumps(self.store.s))
        import tempfile, os
        path = os.path.join(tempfile.mkdtemp(), "s.json")
        open(path, "w").write(json.dumps(data))
        b = FarmStore(path, clock=lambda: self.t)
        st = b.s["settings"]
        self.assertEqual((b.s["accounts"]["1"]["state"], st["runTarget"], st["runsPerAccount"], st["waitDayMinMinutes"]), ("COMPLETE", 20, 3, 60))

    def test_terms_of_1209_move_the_level_to_20_also_for_a_run_under_way(self):
        import json, tempfile, os
        self.store.s["settings"].update(runTarget=22, termsV=1)
        self.store.s["accounts"]["1"].update(state="ON", run={"n": 1, "target": 22, "quests": [], "class": "전사"})
        path = os.path.join(tempfile.mkdtemp(), "s.json")
        open(path, "w").write(json.dumps(self.store.s))
        b = FarmStore(path, clock=lambda: self.t)
        self.assertEqual((b.s["settings"]["runTarget"], b.s["settings"]["termsV"], b.s["accounts"]["1"]["run"]["target"]), (20, 2, 20))

if __name__ == "__main__":
    unittest.main()
