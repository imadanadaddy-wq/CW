import json
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
from mirror import Mirror, rename, row_for, where_of

NAMING = {"roles": {"worker": "RACER", "tower": "TOWER"}, "states": {"ON": "CHALLENGE WEEK", "NEW": "NEWBIE"},
          "activity": {"leveling": "러닝"}, "stages": {"FIELD": "트랙"},
          "levelTo": {"default": "perf", "run1": "speed", "run2": "safety", "run3": "perf"}}
get = lambda url: NAMING

class T(unittest.TestCase):

    def test_bans_go_to_v1_only_as_faults(self):
        sent, fail, kicked = [], [True], []
        def post(url, body):
            if fail[0]: raise OSError("down")
            sent.append(body); return {"ok": True, "repairs": ["E1"]}
        m = Mirror("http://h1", "", 999, post=post, get=get)
        m.on_repair = kicked.append
        m.note_faults([{"car": "c1", "t": 1, "kind": "perma", "why": "Perma ban"}])
        self.assertFalse(m.flush())                                   # V1 down: the signal is kept
        fail[0] = False
        self.assertTrue(m.flush())
        self.assertEqual(sent[0]["faults"], [{"car": "c1", "t": 1, "why": "고장"}]); self.assertEqual(sent[0]["rows"], [])
        self.assertNotIn("bans", sent[0])
        self.assertEqual(kicked, [["E1"]])
        self.assertTrue(m.flush()); self.assertEqual(len(sent), 1)    # sent once

    def test_a_fault_v1_took_is_not_sent_again_when_it_refused_the_rows(self):
        """H1 /api/feed takes the 고장 signals first, on their own, and answers 400 {"ok": false, "repairs"} when only the rows
        were wrong. The signal is done then: sent again it would put a CAR 형 has fixed back in REPAIR. The rows wait a moment."""
        import io, urllib.error
        sent, kicked, mode = [], [], ["refuse"]
        def post(url, body):
            sent.append(body)
            if mode[0] == "refuse":
                raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(json.dumps({"ok": False, "error": "x", "repairs": ["E1"]}).encode()))
            if mode[0] == "down":
                raise urllib.error.HTTPError(url, 502, "Bad Gateway", {}, io.BytesIO(b"<html>"))
            return {"ok": True}
        m = Mirror("http://h1", "", 999, post=post, get=get)
        m.on_repair = kicked.append
        m.note({"name": "c1", "role": "worker", "level": 5, "state": "ON"})
        m.note_faults([{"car": "c1", "t": 1, "kind": "perma"}])
        self.assertFalse(m.flush())
        self.assertEqual((kicked, len(sent[0]["faults"])), ([["E1"]], 1))
        mode[0] = "ok"
        m.note_faults([])
        self.assertTrue(m.flush())                                    # the rows wait (30 s), and the 고장 is not sent again
        self.assertEqual(len(sent), 1)
        m._rows_hold = 0
        self.assertTrue(m.flush())
        self.assertEqual((len(sent), sent[1]["rows"][0]["name"], sent[1].get("faults")), (2, "c1", None))
        mode[0] = "down"                                              # V1 not reached (502 from the way there): kept
        m.note_faults([{"car": "c2", "t": 2, "kind": "perma"}])
        self.assertFalse(m.flush())
        mode[0] = "ok"
        self.assertTrue(m.flush())
        self.assertEqual(sent[-1]["faults"][0]["car"], "c2")

    def test_no_ban_word_reaches_v1(self):
        from mirror import fault
        nm = dict(NAMING, fault={"temp": "일시 고장", "perma": "밴됨"}, states={"BANNED": "BAN"}, **{"pass": ["banText", "note"]})
        self.assertEqual(fault(nm, {"car": "a", "t": 2, "kind": "temp"})["why"], "일시 고장")
        self.assertEqual(fault(nm, {"car": "a", "t": 2, "kind": "perma"})["why"], "고장")          # a ban word in the table is not used
        st = {"accounts": {"7": {"name": "acc7", "level": 18, "state": "BANNED"}}}
        out = rename(nm, row_for(st, 7, {"banText": "Perma ban", "note": "temp ban"}, "login7", 1))
        self.assertEqual((out["state"], out["state_label"], out["x"]), ("BROKEN", "고장", None))
        self.assertNotRegex(json.dumps(out, ensure_ascii=False), "(?i)ban|밴")

    def test_register_progress_goes_to_v1_when_it_changes(self):
        sent, st = [], {"cars": ["a"], "stuck": [], "left": 2, "hour": 1, "max": 25}
        m = Mirror("http://h1", "", 999, post=lambda url, body: sent.append(body) or {"ok": True}, get=get)
        m.register_fn = lambda: dict(st)
        m.flush(); m.flush()                                         # sent once, then only when it changes
        st["cars"] = ["a", "b"]
        m.flush()
        self.assertEqual([b["register"]["cars"] for b in sent], [["a"], ["a", "b"]])
        self.assertEqual(sent[0]["rows"], [])

    def test_waits_go_to_v1_when_they_change(self):
        sent, ws = [], [{"car": "a", "kind": "shift", "why": "곧 출발"}]
        m = Mirror("http://h1", "", 999, post=lambda url, body: sent.append(body) or {"ok": True}, get=get)
        m.waits_fn = lambda: list(ws)
        m.flush(); m.flush()                                         # once, then only when it changes (at most every 5 s)
        ws.clear()
        m._waits_sent = (m._waits_sent[0], m._waits_sent[1] - 10)
        m.flush()
        self.assertEqual([b.get("waits") for b in sent], [[{"car": "a", "kind": "shift", "why": "곧 출발"}], []])

    def test_violet_list_and_checks_go_to_v1(self):
        sent, vl = [], ["1.2.3.4:8000"]
        m = Mirror("http://h1", "", 999, post=lambda url, body: sent.append(body) or {"ok": True}, get=get)
        m.violet_fn = lambda: list(vl)
        m.flush(); m.flush()                                         # the Violet list once, then only when it changes
        vl.append("1.2.3.5:8000")
        m.note_checks([{"name": "1.2.3.4:8000", "passed": True}])
        m.flush()
        self.assertEqual([b.get("violet") for b in sent], [["1.2.3.4:8000"], ["1.2.3.4:8000", "1.2.3.5:8000"]])
        self.assertEqual(sent[1]["checks"], [{"name": "1.2.3.4:8000", "passed": True}])

    def test_unchanged_rows_wait(self):
        import mirror as M
        sent = []
        m = Mirror("http://h1", "", 999, post=lambda url, body: sent.append(body) or {"ok": True}, get=get)
        st = {"accounts": {"7": {"name": "acc7", "level": 18, "state": "ON"}}}
        row = lambda t, lv=18: dict(row_for(dict(accounts={"7": dict(st["accounts"]["7"], level=lv)}), 7, {}, "login7", 1), t=t)
        m.note(row(1)); m.flush()
        m.note(row(2)); m.flush()                                    # only the time changed: not sent
        m.note(row(3, 19)); m.flush()                                # level changed: sent
        self.assertEqual([len(b["rows"]) for b in sent], [1, 1])
        m._last_sent["login7"] = (m._last_sent["login7"][0], m._last_sent["login7"][1] - M.RESEND_S)
        m.note(row(4, 19)); m.flush()                                # unchanged, but RESEND_S passed: sent so V1 sees it alive
        self.assertEqual(len(sent), 3)

    def test_points_and_pass(self):
        from mirror import points
        nm = dict(NAMING, points={"mesoPerPoint": 1000, "itemWeight": 0.5}, **{"pass": ["hp", "inv", "nope"]})
        self.assertEqual(points(nm, 12_500, 4_000), {"points": 14})                 # one number: the meso / item split stays in the hub
        self.assertEqual(points(NAMING, 25_000, None)["points"], 2)          # no "points" section: 10,000 meso = 1
        st = {"accounts": {"7": {"name": "acc7", "level": 18, "state": "NEW"}}}
        r = row_for(st, 7, {"meso": 5000, "hp": 77, "inv": [1, 2], "who": "x"}, "login7", 1)
        r["itemsMeso"] = 3000
        out = rename(nm, r)
        self.assertEqual(out["points"], 6)
        self.assertFalse([k for k in out if "meso" in k or "item" in k])
        self.assertNotIn("meso", out)
        self.assertEqual(out["x"], {"hp": 77})                              # lists are never passed, unknown keys skipped
        self.assertIsNone(rename(NAMING, r)["x"])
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
        m = Mirror("http://h1/", "tok", 999, post=post, get=get)
        m.note(r); self.assertFalse(m.flush())
        fail[0] = False
        r2 = dict(r, level=19); m.note(r2); self.assertTrue(m.flush())
        self.assertEqual(sent[0][0], "http://h1/api/feed")
        self.assertEqual([x["level"] for x in sent[0][1]["rows"]], [19])
        off = Mirror(None, None); off.note(r); self.assertTrue(off.flush())

    def test_where_and_no_proxy_list_to_v1(self):
        class F: pass
        f = F()
        f.f = {"proxyPool": ["1.2.3.4:80", "9.9.9.9:1"], "roster": {"x": {"proxy": "1.2.3.4:80"}},
               "groups": [{"bundle": 3, "n": 1, "accounts": ["x", "y", "z"], "proxy": "1.2.3.4:80"}]}
        self.assertEqual(where_of(f, "x"), {"proxy": "1.2.3.4:80", "group": "3-1"})
        self.assertFalse(hasattr(Mirror, "note_components"))      # V1 makes COMPONENTS: the hub's list is never pushed there

    def test_v1_words_only(self):
        """What leaves for V1 carries V1's names only: map + channel yes (owner, 2026-12-13), no meso split, job, proxy / group / quest / pc key; no tower row."""
        st = {"accounts": {"7": {"name": "acc7", "level": 18, "state": "ON", "activity": "leveling", "class": "전사",
              "run": {"n": 2, "main": False, "class": "궁수"}, "quests": {"1": 2, "2": 2}, "meso": 5}}}
        r = row_for(st, 7, {"stage": "FIELD", "mapName": "숲", "map": 100, "ch": 7, "meso": 25000, "charName": "Abc12"}, "login7", 2)
        r.update({"proxy": "1.2.3.4:80", "group": "2-1", "itemsMeso": 10000})
        naming = dict(NAMING, traits={"궁수": "순항파"})
        x = rename(naming, r)
        self.assertEqual(set(x), {"name", "t", "level", "level_to", "state", "state_label", "activity", "activity_label", "stage",
                                  "stage_label", "league_no", "map_id", "map_name", "ch", "ign", "points", "component", "entry", "x"})   # no RUN / 임무 (owner, 2026-12-13)
        self.assertEqual((x["league_no"], x["entry"], x["component"], x["points"], x["activity"], x["level_to"]),
                         (2, "2-1", "1.2.3.4:80", 3, "running", "perf"))
        self.assertEqual((x["map_name"], x["map_id"], x["ch"], x["ign"]), ("숲", 100, 7, "Abc12"))
        self.assertIsNone(rename(naming, dict(r, mapName="ban town"))["map_name"])
        text = json.dumps({k: v for k, v in x.items() if k not in ("map_name", "ign")}, ensure_ascii=False)
        for word in ("숲", "궁수", "전사", "meso", "quest", "proxy", "worker", "leveling"):
            self.assertNotIn(word, text)
        sent = []
        m = Mirror("http://h1", "", 999, post=lambda u, b: sent.append(b), get=lambda url: naming)
        m.note(row_for(st, None, {"role": "tower", "level": 50, "ch": 1}, None, 1)); m.note(r); m.flush()
        self.assertEqual([y["name"] for y in sent[0]["rows"]], ["login7"])

    def test_rename_with_naming(self):
        st = {"accounts": {"7": {"name": "acc7", "level": 18, "state": "ON", "activity": "leveling",
              "run": {"n": 2, "main": False}, "quests": {}}}}
        r = row_for(st, 7, {"stage": "FIELD", "mapName": "숲"}, "login7", 2)
        r.update({"proxy": "1.2.3.4:80", "group": "3-1"})
        x = rename(NAMING, r)
        self.assertEqual((x["state_label"], x["activity_label"], x["stage_label"], x["level_to"]),
                         ("CHALLENGE WEEK", "러닝", "트랙", "perf"))      # one character only: always perf (owner, 2026-12-13)
        self.assertEqual((x["entry"], x["component"]), ("3-1", "1.2.3.4:80"))
        self.assertEqual(rename(NAMING, dict(r, runMain=True))["level_to"], "perf")
        self.assertEqual(rename(NAMING, dict(r, state="NEW"))["level_to"], "perf")
        self.assertEqual(rename(NAMING, dict(r, state="ERROR"))["state_label"], "ERROR")     # not in the table: kept
        self.assertEqual(rename(NAMING, dict(r, state="BANNED"))["state_label"], "고장")      # but never a ban word

    def test_no_personality_and_no_job_reach_v1(self):
        """형 (2026-12-12): no RACER 성격 any more; the job name never reaches V1 either."""
        st = {"accounts": {"7": {"name": "acc7", "level": 9, "state": "ON", "activity": "leveling", "class": "씨프",
              "run": {"n": 1, "main": False, "class": "씨프"}, "quests": {}}}}
        x = rename(dict(NAMING, traits={"씨프": "몽상가"}), row_for(st, 7, {}, "login7", 2))
        self.assertNotIn("trait", x)
        self.assertNotIn("씨프", json.dumps(x, ensure_ascii=False))

    def test_run_end_level_goes_to_its_skill(self):
        import time as _t
        now = int(_t.time() * 1000)
        st = {"accounts": {"7": {"name": "acc7", "level": None, "state": "ON", "activity": "idle", "class": "궁수", "runs": 1,
              "run": {"n": 2, "main": False, "class": "궁수"}, "lastRun": {"n": 1, "main": False, "class": "전사", "doneAt": now}, "quests": {}}}}
        x = rename(NAMING, row_for(st, 7, {"level": 22}, "login7", 2))
        self.assertEqual((x["level"], x["level_to"]), (22, "perf"))
        st["accounts"]["7"]["lastRun"]["doneAt"] = now - 60_000                     # later reports: the new run has no level yet
        self.assertIsNone(rename(NAMING, row_for(st, 7, {"level": 22}, "login7", 2))["level"])

    def test_missions_go_to_the_farm_once(self):
        got = []
        naming = dict(NAMING, missions={"_help": "x", "ids": ["", ""]})
        m = Mirror(None, "", 999, get=lambda path: naming)
        m.on_missions = got.append
        m.refresh_naming(force=True); m.refresh_naming(force=True)
        self.assertEqual(got, [[]])                                            # blank boxes: none, told once
        naming["missions"] = {"ids": ["1021", " 2050 ", "x"]}
        m.refresh_naming(force=True)
        self.assertEqual(got[-1], [1021, 2050])

    def test_waits_for_naming(self):
        sent, table = [], [None]
        def g(url):
            if table[0] is None: raise OSError("down")
            return table[0]
        m = Mirror("http://h1", "", 999, post=lambda u, b: sent.append((u, b)), get=g)
        m.note({"name": "x", "role": "worker", "level": 3})
        self.assertFalse(m.flush()); self.assertEqual(sent, [])
        table[0] = NAMING
        self.assertTrue(m.flush())
        self.assertEqual(sent[0][1]["rows"][0]["name"], "x")
        table[0] = None                       # H1 down later: the last table is kept
        m._naming_at = 0
        m.note({"name": "y", "role": "worker"}); self.assertTrue(m.flush())

unittest.main()
