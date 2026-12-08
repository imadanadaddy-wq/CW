"""V1's PART schedule decides whose turn it is in a seat (fleet.set_v1plan, via v1sync)."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from farm import FarmStore
from fleet import Fleet, PLAN_FRESH_MS
from secrets_store import SecretStore
from v1sync import V1Sync


def v1(cars=6, comps=2, entries=(("E1", "1", 1, 0), ("E2", "1", 2, 1)), check="승인"):
    return {"leagues": [{"name": "1", "no": 1, "tower": "T"}],
            "cars": [{"name": f"car{i}@m.com", "secret": f"PW{i}"} for i in range(cars)],
            "components": [{"name": f"10.0.0.{i}:80:u{i}:p{i}", "a": f"10.0.0.{i}", "b": "80", "c": f"u{i}", "d": f"p{i}"} for i in range(comps)],
            "entries": [{"name": n, "league": lg, "slot": s, "tower_check": check, "cars": [f"car{3 * k + j}@m.com" for j in range(3)],
                         "component": f"10.0.0.{k}:80:u{k}:p{k}"} for n, lg, s, k in entries]}

H = 3600_000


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
        self.sync = V1Sync("http://v1", "t", self.fl, self.farm._lock, 999, get=lambda url: self.data)

    def slot_of(self, login):
        return self.fl._find_member(login)[0]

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

    def test_banned_car_does_not_play(self):
        self.sync.run_once()
        self.fl.f["roster"]["car1@m.com"]["bad"] = "ban"
        self.assertIsNone(self.fl._turn(self.slot_of("car0@m.com"), self.now))

    def test_off_and_stale(self):
        self.sync.use_schedule = False
        self.sync.run_once()
        self.assertIsNone(self.fl.v1plan)
        self.sync.use_schedule = True
        self.sync.run_once()
        self.assertTrue(self.fl._plan_on(self.now))
        self.assertFalse(self.fl._plan_on(self.now + PLAN_FRESH_MS + 1))  # V1 silent too long: the own plan again


if __name__ == "__main__":
    unittest.main()
