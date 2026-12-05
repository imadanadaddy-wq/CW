"""Farm brain unit tests with a fake clock. Run: python -m unittest discover -s tests/farm -t ."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from farm import FarmStore  # noqa: E402

H = 3_600_000
ACCOUNTS = [{"id": 1, "name": "a1"}, {"id": 2, "name": "a2"}]
CLASSES = ["Hero", "Bishop", "Bowmaster"]


class FarmCycleTest(unittest.TestCase):
    def setUp(self):
        self.t = 1_700_000_000_000
        self.store = FarmStore(None, clock=lambda: self.t)

    def hello(self, current, **extra):
        return self.store.hello({"accounts": ACCOUNTS, "classes": CLASSES, "current": current, "stage": "LOGIN", **extra})["cmd"]

    def report(self, account, event, **kw):
        return self.store.report({"account": account, "event": event, **kw})["cmd"]

    def test_full_cycle(self):
        s = self.store.s
        cmd = self.hello(1)
        self.assertEqual(cmd["action"], "level")
        self.assertTrue(cmd["needCreate"])
        self.assertNotEqual(cmd["class"], "Bishop")                    # mage excluded by default
        self.assertIn("Bishop", s["settings"]["excluded"])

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
        self.store.update_settings({"targetLevel": 20, "restMinMinutes": 90, "restMaxMinutes": 30, "classMode": "fixed", "fixedClass": "Hero"})
        st = self.store.s["settings"]
        self.assertEqual((st["targetLevel"], st["restMaxMinutes"], st["classMode"]), (20, 90, "fixed"))
        self.store.account_action({"id": "1", "action": "reset"})
        self.assertEqual(self.store.decide(1)["class"], "Hero")

    def test_state_survives_restart(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "farm_state.json")
        a = FarmStore(path, clock=lambda: self.t)
        a.hello({"accounts": ACCOUNTS, "classes": CLASSES, "current": 1})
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
        a.s["classes"] = ["Hero"]
        a.flush_now()
        b = FarmStore(path)
        self.assertTrue(b.persist["loaded"])
        self.assertEqual(b.s["classes"], ["Hero"])
        bad = FarmStore("/proc/nope/farm_state.json")
        self.assertIsNotNone(bad.persist["writeError"])


if __name__ == "__main__":
    unittest.main()
