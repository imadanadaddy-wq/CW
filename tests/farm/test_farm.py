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
        self.assertEqual(self.store.s["accounts"]["1"]["state"], "ERROR")
        for _ in range(3):
            self.report(2, "error", code="switch_character", msg="x")
        self.assertEqual(self.store.s["accounts"]["2"]["state"], "ERROR")
        self.assertEqual(self.store.decide(2)["action"], "finish")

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

    def test_run_is_pinned_and_holds_at_21(self):
        a = self.store.s["accounts"]["1"]
        self.assertEqual(a["state"], "WAIT")
        self.t += 73 * H
        cmd = self.rep("heartbeat", level=15, charName="MAIN", stage="FIELD")
        self.assertEqual(a["state"], "ON")
        self.assertEqual(a["mainChar"], "MAIN")
        self.assertEqual((cmd["action"], cmd["target"], cmd["needCreate"]), ("level", 21, True))
        self.assertIn(cmd["class"], CLASSES)                                      # one of the four jobs (no magician in the list)
        pinned = cmd["class"]
        self.assertEqual(cmd["profile"], pinned)
        self.rep("char_created", charName="ALT1", **{"class": "궁수" if pinned != "궁수" else "전사"})
        self.assertEqual(a["class"], pinned)                                       # a different class report cannot move the run
        for lv in (5, 20):
            cmd = self.rep("heartbeat", level=lv, charName="ALT1", stage="FIELD")
            self.assertEqual((cmd["action"], cmd["class"], cmd["target"]), ("level", pinned, 21))
        self.rep("heartbeat", level=300, charName="MAIN", stage="FIELD")           # the main's level never ends the run
        self.assertTrue(a["run"])
        cmd = self.rep("heartbeat", level=21, charName="ALT1", stage="FIELD")
        self.assertFalse(a["runDone"])                                            # run 1 of 2: the next one starts by itself (slot 3)
        self.assertEqual((a["runs"], a["run"]["n"], a["charName"]), (1, 2, None))
        self.assertEqual((cmd["action"], cmd["needCreate"], cmd["target"]), ("level", True, 21))
        self.assertEqual(self.rep("heartbeat", level=21, charName="ALT1", stage="FIELD")["action"], "level")   # the old character's level ends nothing
        self.assertEqual(a["run"]["n"], 2)
        self.rep("char_created", charName="ALT2")
        cmd = self.rep("heartbeat", level=21, charName="ALT2", stage="FIELD")
        self.assertTrue(a["runDone"])                                             # 2 of 2: slots full, holds
        self.assertIsNone(a["run"])
        self.assertEqual(a["runs"], 2)
        self.assertNotEqual(cmd["action"], "level")
        self.assertEqual(a["mainChar"], "MAIN")

    def test_one_run_per_account_holds_after_the_first(self):
        self.store.update_settings({"runsPerAccount": 1})
        a = self.store.s["accounts"]["1"]
        self.t += 73 * H
        self.rep("heartbeat", level=15, charName="MAIN", stage="FIELD")
        self.rep("char_created", charName="ALT1")
        self.rep("heartbeat", level=21, charName="ALT1", stage="FIELD")
        self.assertTrue(a["runDone"])
        self.assertEqual(a["runs"], 1)

    def test_next_run_picks_again_and_needs_ready(self):
        a = self.store.s["accounts"]["1"]
        self.assertIn("error", self.store.account_action({"id": 1, "action": "next_run"}))   # still WAIT
        self.t += 73 * H
        self.rep("heartbeat", level=15, charName="MAIN", stage="FIELD")
        self.rep("char_created", charName="ALT1")
        self.rep("heartbeat", level=21, charName="ALT1", stage="FIELD")
        self.rep("char_created", charName="ALT2")
        self.rep("heartbeat", level=21, charName="ALT2", stage="FIELD")
        self.assertTrue(a["runDone"])
        self.assertEqual(self.store.account_action({"id": 1, "action": "next_run"}), {"ok": True})
        cmd = self.rep("heartbeat", level=21, charName="ALT2", stage="FIELD")
        self.assertEqual((cmd["action"], cmd["needCreate"], cmd["target"]), ("level", True, 21))
        self.assertEqual(a["run"]["n"], 3)


if __name__ == "__main__":
    unittest.main()
