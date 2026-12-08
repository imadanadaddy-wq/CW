import os, sys, tempfile, threading, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from farm import FarmStore
from fleet import Fleet
from secrets_store import SecretStore
from v1sync import V1Sync, translate


def v1(cars=6, comps=2, entries=(("E1", "1", 1, 0), ("E2", "1", 2, 1)), check="승인"):
    return {"leagues": [{"name": "1", "no": 1, "tower": "T"}], "schedule": {"blocks": []},
            "cars": [{"name": f"car{i}@m.com", "secret": f"PW{i}"} for i in range(cars)],
            "components": [{"name": f"10.0.0.{i}:80:u{i}:p{i}", "a": f"10.0.0.{i}", "b": "80", "c": f"u{i}", "d": f"p{i}"} for i in range(comps)],
            "entries": [{"name": n, "league": lg, "slot": s, "tower_check": check, "cars": [f"car{3 * k + j}@m.com" for j in range(3)],
                         "component": f"10.0.0.{k}:80:u{k}:p{k}"} for n, lg, s, k in entries]}


class T(unittest.TestCase):
    def setUp(self):
        self.farm = FarmStore(None)
        self.store = SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok")
        self.fl = Fleet(self.farm, self.store)
        self.fl.set_pc({"pc": 1, "sessions": 3})
        self.data = v1()
        self.sync = V1Sync("http://v1", "t", self.fl, self.farm._lock, 999, get=lambda url: self.data)

    def test_translate(self):
        w = translate(v1())
        self.assertEqual(len(w["accounts"]), 6)
        self.assertEqual(w["proxies"][0], {"ip": "10.0.0.0", "port": "80", "user": "u0", "pw": "p0"})
        self.assertEqual([(g["bundle"], g["n"], g["proxy"]) for g in w["groups"]], [(1, 1, "10.0.0.0:80"), (1, 2, "10.0.0.1:80")])
        d = v1(); d["entries"][0]["league"] = None
        self.assertEqual(len(translate(d)["groups"]), 1)

    def test_league_number_only(self):
        d = {"leagues": [{"name": "3", "no": 3, "brand": "SECRET BRAND"}, {"name": "x", "brand": "no number"}],
             "cars": [{"name": f"c{i}"} for i in range(6)],
             "components": [{"name": "p", "a": "1.1.1.1", "b": "80", "c": "u", "d": "p"}],
             "entries": [{"name": "E1", "league": "3", "slot": 1, "cars": ["c0", "c1", "c2"], "component": "p"},
                         {"name": "E2", "league": "x", "slot": 1, "cars": ["c3", "c4", "c5"], "component": "p"}]}
        out = translate(d)
        self.assertEqual([(g["bundle"], g["n"]) for g in out["groups"]], [(3, 1)])     # a league with no number: no group
        self.assertNotIn("BRAND", repr(out))

    def test_league_is_the_pc(self):
        """LEAGUE = the old PC: ENTRY (league N, slot s) sits in seat s of PC N; the PC gets as many seats as its highest slot."""
        self.data = v1(cars=9, comps=3, entries=(("A", "1", 2, 0), ("B", "2", 3, 1), ("C", "2", 1, 2)))
        self.data["leagues"].append({"name": "2", "no": 2})
        self.assertTrue(self.sync.run_once()["ok"])
        f = self.fl.f
        self.assertEqual(f["pcs"]["1"]["sessions"], 2); self.assertEqual(f["pcs"]["2"]["sessions"], 3)
        name = {g["id"]: f"{g['bundle']}-{g['n']}" for g in f["groups"]}
        seats = {k: name.get(s.get("group")) for k, s in f["slots"].items()}
        self.assertEqual(seats, {"1-1": None, "1-2": "1-2", "2-1": "2-1", "2-2": None, "2-3": "2-3"})
        self.assertEqual(self.fl._pc_of_account(None), 0)

    def test_dry_only_shows_what_would_change(self):
        self.sync.run_once()                                            # applied once: 6 accounts, groups 1-1 and 1-2
        before = (sorted(self.fl.f["roster"]), list(self.fl.f["proxyPool"]), [g["accounts"] for g in self.fl.f["groups"]])
        self.data = v1(cars=6, comps=3, entries=(("E2", "1", 2, 1),))
        self.data["cars"] = [c for c in self.data["cars"] if c["name"] != "car0@m.com"]
        self.data["cars"].append({"name": "new@m.com", "secret": "x"})
        self.fl.plan_mode = False
        dry = V1Sync("http://v1", "t", self.fl, self.farm._lock, 999, get=lambda url: self.data, dry=True)
        self.assertFalse(self.fl.plan_mode)                              # dry never takes over the plan
        self.assertEqual(dry.run_once(), {"dry": True})
        pv = dry.status()["preview"]
        self.assertEqual(pv["v1"]["cars"], 6); self.assertEqual(pv["v1"]["entries"], 1)
        self.assertEqual(pv["accountsOut"], ["car0@m.com"]); self.assertEqual(pv["accountsIn"], 1)
        self.assertEqual(pv["groupsOut"], ["1-1"]); self.assertEqual(pv["proxiesIn"], 1)
        self.assertEqual(before, (sorted(self.fl.f["roster"]), list(self.fl.f["proxyPool"]), [g["accounts"] for g in self.fl.f["groups"]]))

    def test_unchanged_v1_is_not_applied_again(self):
        self.assertTrue(self.sync.run_once()["changed"])
        seen = []
        self.sync._get = lambda url: seen.append(url)                  # 304: None
        out = self.sync.run_once()
        self.assertEqual(out, {"ok": True, "changed": False, "same": True})
        self.assertTrue(seen[0].endswith("/api/all?hub=1"))
        self.assertEqual(self.sync.status()["result"]["accounts"], 6)   # the hub page keeps the last applied numbers

    def test_sync_adds_changes_removes(self):
        out = self.sync.run_once()
        self.assertTrue(out["ok"] and out["changed"], out)
        f = self.fl.f
        self.assertEqual(sorted(f["roster"]), sorted(f"car{i}@m.com" for i in range(6)))
        self.assertEqual(f["proxyPool"], ["10.0.0.0:80", "10.0.0.1:80"])
        self.assertEqual([(g["bundle"], g["n"], g["accounts"][0], g["proxy"]) for g in f["groups"]],
                         [(1, 1, "car0@m.com", "10.0.0.0:80"), (1, 2, "car3@m.com", "10.0.0.1:80")])
        self.assertEqual(f["roster"]["car4@m.com"]["proxy"], "10.0.0.1:80")
        self.assertEqual(self.store.data["accounts"]["car2@m.com"]["pw"], "PW2")
        self.assertEqual(self.store.proxy_credentials("10.0.0.1:80"), {"user": "u1", "pw": "p1"})
        gid = f["groups"][1]["id"]
        f["groups"][1]["hold"] = {"t": 1, "why": "ban"}
        # nothing changed in V1: nothing changes here
        self.assertFalse(self.sync.run_once()["changed"])
        # V1: E2 gets a new COMPONENTS, E1 is removed, one CAR deleted
        self.data = v1(cars=6, comps=3, entries=(("E2", "1", 2, 1),))
        self.data["entries"][0]["component"] = "10.0.0.2:80:u2:p2"
        self.data["cars"] = [c for c in self.data["cars"] if c["name"] != "car0@m.com"]
        out = self.sync.run_once()
        self.assertTrue(out["changed"])
        self.assertEqual([(g["id"], g["n"], g["proxy"]) for g in f["groups"]], [(gid, 2, "10.0.0.2:80")])
        self.assertTrue(f["groups"][0].get("hold"))                     # a hold stays with its group
        self.assertNotIn("car0@m.com", f["roster"])
        self.assertEqual(f["roster"]["car1@m.com"]["proxy"], "")       # no group any more
        self.assertEqual(f["roster"]["car4@m.com"]["proxy"], "10.0.0.2:80")

    def test_empty_v1_applies_nothing(self):
        self.sync.run_once()
        self.data = {"cars": [], "components": [], "entries": [], "leagues": []}
        out = self.sync.run_once()
        self.assertIn("error", out)
        self.assertEqual(len(self.fl.f["roster"]), 6)

    def test_v1_down(self):
        def boom(url): raise OSError("down")
        s = V1Sync("http://v1", "", self.fl, self.farm._lock, 999, get=boom)
        self.assertIn("down", s.run_once()["error"])
        self.assertFalse(V1Sync(None, None, self.fl, self.farm._lock).on)


unittest.main()
