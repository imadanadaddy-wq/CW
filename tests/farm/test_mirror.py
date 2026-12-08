import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from mirror import Mirror, row_for

class T(unittest.TestCase):
    def test_row_and_flush(self):
        st = {"accounts": {"7": {"name": "acc7", "level": 18, "state": "ON", "activity": "leveling",
              "run": {"n": 2, "main": False}, "runs": 1, "quests": {"1": 2, "2": 1}, "meso": 5}}}
        r = row_for(st, 7, {"stage": "FIELD", "ch": 3, "map": 100, "meso": 99}, "login7", 2)
        self.assertEqual((r["name"], r["role"], r["level"], r["run"], r["quests"], r["meso"], r["pc"]), ("login7", "worker", 18, 2, 1, 99, 2))
        self.assertIsNone(row_for(st, 8, {}, None, None))
        t = row_for(st, None, {"role": "tower", "level": 50, "ch": 1}, None, 1)
        self.assertEqual((t["name"], t["role"], t["level"]), ("tower-1", "tower", 50))
        sent = []
        fail = [True]
        def post(url, body):
            if fail[0]: raise OSError("down")
            sent.append((url, body))
        m = Mirror("http://h1/", "tok", 999, post=post)
        m.note(r); self.assertFalse(m.flush())
        fail[0] = False
        r2 = dict(r, level=19); m.note(r2); self.assertTrue(m.flush())
        self.assertEqual(sent[0][0], "http://h1/api/feed")
        self.assertEqual([x["level"] for x in sent[0][1]["rows"]], [19])
        off = Mirror(None, None); off.note(r); self.assertTrue(off.flush())

unittest.main()
