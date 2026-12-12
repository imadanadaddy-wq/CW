"""Review round 1: matching of old profiles, load spreading, rotation / 72 h WAIT, auto refill, provisioning names.
Run: python3 -m unittest tests.farm.test_review"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from farm import FarmStore
import fleet
from fleet import Fleet, HOUR, DAY, mask_match, spread_ms, windows
from secrets_store import SecretStore


class Clock:
    def __init__(self, t=1_700_000_000_000):
        self.t = t
    def __call__(self):
        return self.t


def make(sessions=1, accounts=3, clock=None, path=None):
    clock = clock or Clock()
    farm = FarmStore(path, clock=clock)
    fl = Fleet(farm)
    fl.set_pc({"pc": 1, "sessions": sessions})
    fl.import_roster({"accounts": [{"id": f"user{i}@mail.com"} for i in range(accounts)]})
    return farm, fl, clock


def settle(fl, clock, slot_i=0, after=3 * 60_000, left=40 * 60_000):
    """Walk the clock until the seat has a scheduled account whose block started a while ago and still lasts."""
    clock.t += 2 * 60_000
    for _ in range(2000):
        cur = fl._locate(fl._pc_slots(1)[slot_i], clock.t)["cur"]
        if cur and clock.t - cur["start"] > after and cur["end"] - clock.t > left:
            return cur
        clock.t += 60_000
    raise AssertionError("no block found")


def web(fl, clock, profiles, complete=True, pcs=("1",)):
    return fl.web_sync({"computers": [{"name": n, "online": True} for n in pcs], "profiles": profiles, "complete": complete})


class Masks(unittest.TestCase):
    def test_mask_shapes(self):
        self.assertTrue(mask_match("kin***@yahoo.com", "kinabc@yahoo.com"))
        self.assertTrue(mask_match("kin*****@yahoo.com", "kinabc@yahoo.com"))        # any number of stars (two or more)
        self.assertTrue(mask_match("KIN**@Yahoo.com", "kinabc@yahoo.com"))
        self.assertFalse(mask_match("kin***@yahoo.com", "kinabc@yahoo.co.kr"))
        self.assertFalse(mask_match("kin***@ya***.com", "kinabc@yahoo.com"))         # a shape we do not know: no guess
        self.assertFalse(mask_match("kin***x@yahoo.com", "kinabcx@yahoo.com"))
        self.assertFalse(mask_match("***@yahoo.com", "kinabc@yahoo.com"))            # no head at all fits everybody
        self.assertFalse(mask_match("kin***@yahoo.com", "kinabc"))


class OldProfiles(unittest.TestCase):
    def test_old_group_named_profile_marks_the_ban_even_when_a_new_profile_exists(self):
        farm, fl, clock = make()
        fl.f["roster"]["user0@mail.com"]["profName"] = "1-1-A"                         # created later by the provisioner
        r = web(fl, clock, [{"name": "1-1-A", "banned": False}, {"name": "1-1_user0@mail.com", "banned": True, "ban": "Game account blocked"},
                            {"name": "2-1_user1@mail.com", "banned": True, "ban": "Game account blocked"}])
        self.assertEqual(r["marked"], 2)
        self.assertTrue(fl._acct_bad("user0@mail.com") and fl._acct_bad("user1@mail.com") and not fl._acct_bad("user2@mail.com"))
        r = web(fl, clock, [{"name": "1-1-A", "banned": False}, {"name": "1-1_user0@mail.com", "banned": False}, {"name": "2-1_user1@mail.com", "banned": False}])
        self.assertEqual(r["cleared"], 2)                                              # the web mark follows the page

    def test_names_differ_only_by_case(self):
        farm, fl, clock = make()
        r = web(fl, clock, [{"name": "USER0@mail.com", "banned": True, "ban": "x"}])
        self.assertEqual(r["marked"], 1)
        self.assertTrue(fl._acct_bad("user0@mail.com"))

    def test_masked_card_needs_one_login_or_the_same_proxy(self):
        farm, fl, clock = make(accounts=0)
        fl.import_roster({"accounts": [{"id": "leixyz@yahoo.com", "proxy": "10.0.0.1:80"}, {"id": "leiqqq@yahoo.com", "proxy": "10.0.0.2:80"},
                                       {"id": "kinabc@yahoo.com", "proxy": "10.0.0.3:80"}]})
        r = web(fl, clock, [{"name": "lei***@yahoo.com", "email": "lei***@yahoo.com", "proxy": "10.0.0.2:80", "banned": True, "ban": "blocked"},
                            {"name": "x", "email": "kin***@yahoo.com", "proxy": "9.9.9.9:80", "banned": True, "ban": "blocked"}])
        self.assertEqual(r["marked"], 1)
        self.assertTrue(fl._acct_bad("leiqqq@yahoo.com"))                              # two logins fit lei***, only this one is on that proxy
        self.assertFalse(fl._acct_bad("leixyz@yahoo.com"))
        self.assertFalse(fl._acct_bad("kinabc@yahoo.com"))                             # the mask fits, the proxy says it is another account

    def test_masked_card_is_not_used_from_a_partial_read_or_when_two_cards_fit(self):
        farm, fl, clock = make(accounts=0)
        fl.import_roster({"accounts": [{"id": "kinabc@yahoo.com"}]})
        card = {"name": "kin***@yahoo.com", "banned": True, "ban": "blocked"}
        self.assertEqual(web(fl, clock, [card], complete=False)["marked"], 0)
        self.assertEqual(web(fl, clock, [card, dict(card, name="other", email="kin***@yahoo.com")])["marked"], 0)
        self.assertEqual(web(fl, clock, [card])["marked"], 1)

    def test_a_card_that_two_logins_claim_belongs_to_nobody(self):
        farm, fl, clock = make()
        fl.f["roster"]["user1@mail.com"]["profName"] = "user0@mail.com"                # a wrong link: now both claim the card
        r = web(fl, clock, [{"name": "user0@mail.com", "banned": True, "ban": "x"}])
        self.assertEqual(r["marked"], 0)
        self.assertFalse(fl._acct_bad("user0@mail.com") or fl._acct_bad("user1@mail.com"))

    def test_pc_name_with_leading_zero(self):
        farm, fl, clock = make()
        fl.web_sync({"computers": [{"name": "01", "online": True}, {"name": "007", "online": True}], "profiles": [], "complete": True})
        self.assertEqual(sorted(fl.f["pcs"]), ["1", "7"])

    def test_old_card_name_is_what_the_agent_presses_and_what_counts_as_running(self):
        farm, fl, clock = make()
        cur = settle(fl, clock)
        login = fl._pc_slots(1)[0]["members"][cur["idx"]]
        got = web(fl, clock, [{"name": "1-1_" + login, "banned": False}])["launch"]
        self.assertEqual([(x["login"], x["profile"]) for x in got], [(login, "1-1_" + login)])
        web(fl, clock, [{"name": "1-1_" + login, "banned": False, "pcBadge": "on 1"}])
        self.assertTrue(fl._member(login, clock.t)["online"])
        clock.t += fleet.LAUNCH_RETRY_MS + 1
        self.assertEqual(web(fl, clock, [{"name": "1-1_" + login, "banned": False, "pcBadge": "on 1"}])["launch"], [])


class RunState(unittest.TestCase):
    def setUp(self):
        self.farm, self.fl, self.clock = make()
        self.cur = settle(self.fl, self.clock)
        self.slot = self.fl._pc_slots(1)[0]
        self.login = self.slot["members"][self.cur["idx"]]
        self.other = self.slot["members"][(self.cur["idx"] + 1) % 3]

    def test_an_old_active_list_does_not_block_a_launch_for_ever(self):
        fl, clock = self.fl, self.clock
        web(fl, clock, [{"name": self.login, "pcBadge": "on 1"}])
        self.assertEqual(fl.web_launch(), [])
        clock.t += fleet.WEB_ALIVE_MS + 1                                    # only partial reads since then: the list is unknown now
        self.assertEqual([x["login"] for x in web(fl, clock, [], complete=False)["launch"]], [self.login])

    def test_seat_waits_while_another_account_of_it_is_still_active(self):
        fl, clock = self.fl, self.clock
        r = web(fl, clock, [{"name": self.other, "pcBadge": "on 1"}])
        self.assertEqual(r["launch"], [])                                    # one client per session
        self.assertEqual(fl.public_state("main")["alerts"].get("held"), 1)
        r = web(fl, clock, [{"name": self.other}])
        self.assertEqual([x["login"] for x in r["launch"]], [self.login])
        self.assertNotIn("held", fl.public_state("main")["alerts"])

    def test_launch_that_never_shows_active_raises_an_alert_and_slows_down(self):
        fl, clock = self.fl, self.clock
        for i in range(fleet.WEB_TRY_ALERT):
            self.assertEqual(len(web(fl, clock, [{"name": self.login}])["launch"]), 1, i)
            clock.t += fleet.LAUNCH_RETRY_MS + 1
        self.assertEqual(fl.public_state("main")["alerts"].get("launchFail"), 1)
        self.assertEqual(fl._member(self.login, clock.t)["launchFail"], fleet.WEB_TRY_ALERT)
        self.assertEqual(web(fl, clock, [{"name": self.login}])["launch"], [])              # now only every 10 minutes
        clock.t += fleet.WEB_RETRY_SLOW_MS
        self.assertEqual(len(web(fl, clock, [{"name": self.login}])["launch"]), 1)
        web(fl, clock, [{"name": self.login, "pcBadge": "on 1"}])                           # it came up
        self.assertNotIn("launchFail", fl.public_state("main")["alerts"])

    def test_active_on_site_without_controller_is_flagged_after_a_while(self):
        fl, clock = self.fl, self.clock
        card = [{"name": self.login, "pcBadge": "on 1"}]
        web(fl, clock, card)
        m = fl._member(self.login, clock.t)
        self.assertTrue(m["online"] and m["web"] and "noCtl" not in m)
        clock.t += fleet.CTL_GRACE_MS + 1000
        web(fl, clock, card)
        self.assertTrue(fl._member(self.login, clock.t)["noCtl"])
        self.assertEqual(fl.public_state("main")["alerts"].get("noCtl"), 1)
        fl.hello({"pc": 1, "current": 100, "profiles": [{"id": 100, "name": self.login, "running": True}], "proxies": [], "classes": ["Hero"], "stage": "FIELD"})
        m = fl._member(self.login, clock.t)
        self.assertTrue(m["online"] and "noCtl" not in m and "web" not in m)                # its controller reports now
        self.assertNotIn("noCtl", fl.public_state("main")["alerts"])

    def test_controller_alive_means_no_launch(self):
        fl, clock = self.fl, self.clock
        fl.hello({"pc": 1, "current": 100, "profiles": [{"id": 100, "name": self.login, "running": True}], "proxies": [], "classes": ["Hero"], "stage": "FIELD"})
        self.assertEqual(web(fl, clock, [], complete=False)["launch"], [])

    def test_agent_gone_is_an_alert(self):
        fl, clock = self.fl, self.clock
        self.assertEqual(fl.public_state("main")["agent"], "never")
        fl.web_sync({"ask": True})
        self.assertEqual(fl.public_state("main")["agent"], "on")
        clock.t += fleet.WEB_ALIVE_MS + 1
        st = fl.public_state("main")
        self.assertEqual((st["agent"], st["alerts"].get("agentOff")), ("off", 1))

    def test_issued_marks_are_pruned(self):
        fl, clock = self.fl, self.clock
        fl.f["issued"]["w:gone"] = {"t": clock.t - fleet.ISSUED_KEEP_MS - 1}
        web(fl, clock, [])
        self.assertNotIn("w:gone", fl.f["issued"])


class Spreading(unittest.TestCase):
    def test_delay_is_fixed_per_account_and_day_and_not_uniform(self):
        vals = [spread_ms("seed", f"acc{i}", 19700) for i in range(400)]
        self.assertEqual(vals, [spread_ms("seed", f"acc{i}", 19700) for i in range(400)])
        self.assertTrue(all(fleet.SPREAD_MIN_MS <= v <= fleet.SPREAD_MAX_MS for v in vals))
        self.assertNotEqual(spread_ms("seed", "acc1", 19700), spread_ms("seed", "acc1", 19701))
        self.assertGreater(len(set(vals)), 350)                                             # practically no two alike
        mid = (fleet.SPREAD_MIN_MS + fleet.SPREAD_MAX_MS) / 2
        self.assertGreater(sum(1 for v in vals if v < mid), 240)                            # most are short, a few are long
        self.assertGreater(sum(1 for v in vals if v > mid), 40)

    def _fleet(self, seats=12):
        farm, fl, clock = make(sessions=seats, accounts=seats * 3)
        settle(fl, clock)
        return farm, fl, clock

    def _drain(self, fl, clock, limit_s=400):
        """Agent reports every second; returns {login: second it was handed out}."""
        at = {}
        for sec in range(limit_s):
            for x in web(fl, clock, [], complete=False)["launch"]:
                at.setdefault(x["login"], sec)
            clock.t += 1000
        return at

    def test_after_a_restart_seats_start_one_after_another_with_the_same_delays(self):
        farm, fl, clock = self._fleet()
        due = [s["members"][fl._locate(s, clock.t)["cur"]["idx"]] for s in fl._pc_slots(1) if fl._locate(s, clock.t)["cur"]]
        self.assertGreater(len(due), 6)
        state = json.loads(json.dumps(farm.s))                      # what a restart finds on disk

        def restart():
            farm2 = FarmStore(None, clock=clock); farm2.s = json.loads(json.dumps(state))
            return Fleet(farm2)
        t0 = clock.t
        a = self._drain(restart(), clock, 1200)                      # 5 at once per LEAGUE until their games come up (here they never do)
        clock.t = t0
        b = self._drain(restart(), clock, 1200)
        started = {k: v for k, v in a.items() if k in due}
        self.assertEqual(set(started), set(due))
        self.assertEqual(a, b)                                       # same order and same seconds after every restart
        self.assertGreaterEqual(min(started.values()), fleet.SPREAD_MIN_MS // 1000)
        self.assertGreater(len(set(started.values())), len(due) // 2)        # not in one moment
        per_sec = {}
        for v in started.values():
            per_sec[v] = per_sec.get(v, 0) + 1
        self.assertLessEqual(max(per_sec.values()), fleet.WEB_LAUNCH_MAX)
        for t in started.values():                                   # never more than 5 starting in one LEAGUE at once
            self.assertLessEqual(sum(1 for v in started.values() if t <= v < t + fleet.STARTING_MS // 1000), fleet.LAUNCH_AT_ONCE)

    def test_league_launch_all_hands_out_every_due_racer_at_once(self):
        farm, fl, clock = self._fleet(seats=24)
        clock.t += 40 * 60_000                                       # past every spreading delay: all seats are due
        first = web(fl, clock, [], complete=False)["launch"]
        self.assertEqual(len(first), fleet.LAUNCH_AT_ONCE)          # normally 15 per LEAGUE at once
        clock.t += 1000
        self.assertEqual(web(fl, clock, [], complete=False)["launch"], [])
        fl.force_launch([{"league": "1", "t": 5}, {"league": "x", "t": 1}], clock.t)   # V1 PIT "다 켜기"
        clock.t += 1000
        rest = web(fl, clock, [], complete=False)["launch"]
        due = [s for s in fl._pc_slots(1) if fl._locate(s, clock.t)["cur"]]
        self.assertGreater(len(due), fleet.LAUNCH_AT_ONCE)
        self.assertEqual(len(rest), len(due) - len(first))           # the others at once, the just-pressed ones not again
        self.assertFalse({x["login"] for x in rest} & {x["login"] for x in first})
        fl.force_launch([{"league": "1", "t": 5}], clock.t)          # the same request again: nothing new
        clock.t += 1000
        self.assertEqual(web(fl, clock, [], complete=False)["launch"], [])
        clock.t += fleet.FORCE_LAUNCH_MS
        self.assertIsNone(fl._forced(1, clock.t))

    def test_an_agent_of_one_league_gets_only_its_launches_and_its_log_is_kept(self):
        farm, fl, clock = self._fleet(seats=6)
        clock.t += 40 * 60_000
        body = lambda lg, log: {"computers": [{"name": "1", "online": True}], "profiles": [], "complete": False, "league": lg, "log": log, "ver": "x"}
        self.assertEqual(fl.web_sync(body(2, ["12:00:00 읽기 완료"]))["launch"], [])       # LEAGUE 2's agent: nothing of LEAGUE 1
        got = fl.web_sync(body(1, ["12:00:01 읽기 완료", "12:00:02 Launch 누름"]))["launch"]
        self.assertTrue(got and all(x["pc"] == 1 for x in got))
        view = {a["league"]: a for a in fl.agents_view()}
        self.assertEqual(sorted(view), [1, 2])
        self.assertTrue(view[1]["on"])
        self.assertEqual(view[1]["log"][-1], "12:00:02 출발 누름")            # in V1's words (it goes to V1's AGENT tab)
        fl.web_sync(body(1, ["12:00:03 컴퓨터 1: 온라인  프로필 45개/45  밴 2개", "12:00:04 Launch 못 누름: 컴퓨터 1 · 프로필 '1-1-A' banned"]))
        fl.web_sync(dict(body(1, []), note="read_fail", msg="프록시 화면 Ban notice"))
        v1 = {a["league"]: a for a in fl.agents_view()}[1]
        self.assertEqual(v1["log"][-2:], ["12:00:03 LEAGUE 1: 온라인  RACER 45개/45  고장 2개", "12:00:04 출발 못 누름: LEAGUE 1 · RACER '1-1-A' 고장"])
        self.assertEqual(v1["noteMsg"], "COMPONENTS 화면 고장 notice")
        import json, re as _re
        self.assertIsNone(_re.search(r"(?i)밴|\bban", json.dumps(fl.agents_view(), ensure_ascii=False)))   # 형: never on V1
        self.assertIn("Bulk From Bank", fleet.v1_words("Bulk From Bank"))       # other words that start with "ban" stay
        clock.t += fleet.DAY + 1
        self.assertEqual(fl.agents_view(), [])

    def test_a_hand_out_that_never_reached_the_agent_is_given_again_at_once(self):
        farm, fl, clock = self._fleet(seats=6)
        clock.t += 40 * 60_000
        full = {"computers": [{"name": "1", "online": True}], "profiles": [], "complete": False, "league": 1}
        ask = {"ask": True, "league": 1}
        old = fl.web_sync(dict(full))["launch"]                       # an agent that does not say "re": as before
        self.assertTrue(old)
        clock.t += 2000
        self.assertEqual(fl.web_sync(dict(ask))["launch"], [])
        clock.t += fleet.LAUNCH_RETRY_MS
        first = fl.web_sync(dict(ask, re=1))["launch"]                # the answer is lost on the way ...
        self.assertEqual(len(first), len(old))
        clock.t += 2000
        again = fl.web_sync(dict(ask, re=1))["launch"]                # ... its next look has no results: the same ones again, now
        self.assertEqual([x["login"] for x in again], [x["login"] for x in first])
        self.assertEqual(fl.f["roster"][first[0]["login"]]["webTry"], 1)        # the lost one does not count
        clock.t += 2000
        done = [{"login": x["login"], "ok": True, "why": ""} for x in again]
        self.assertEqual(fl.web_sync(dict(ask, re=1, launchDone=done))["launch"], [])
        fl.web_sync(dict(ask, re=1, launchDone=done))                 # the same results twice: counted once
        self.assertEqual(fl.f["roster"][first[0]["login"]]["webPress"], 1)
        clock.t += 2000
        self.assertEqual(fl.web_sync(dict(ask, re=1))["launch"], [])   # answered: not again before the retry time
        self.assertEqual(fl.web_sync(dict(ask, re=1, league=2))["launch"], [])

    def test_after_halt_resume_seats_start_one_after_another(self):
        farm, fl, clock = self._fleet()
        clock.t += 5 * 60_000
        fl.halt_set({"action": "halt"})
        self.assertEqual(web(fl, clock, [], complete=False)["launch"], [])
        clock.t += 60_000
        fl.halt_set({"action": "resume"})
        self.assertEqual(web(fl, clock, [], complete=False)["launch"], [])              # nothing in the very moment of the resume
        at = self._drain(fl, clock, 200)
        self.assertGreater(len(at), 6)
        self.assertGreaterEqual(min(at.values()), fleet.SPREAD_MIN_MS // 1000)
        self.assertGreater(max(at.values()) - min(at.values()), 5)

    def test_off_shift_clients_close_after_their_own_delay_and_halt_closes_at_once(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        cur = settle(fl, clock)
        slot = fl._pc_slots(1)[0]
        login = slot["members"][cur["idx"]]
        profs = [{"id": 100 + i, "name": f"user{i}@mail.com", "running": False} for i in range(3)]
        pid = next(p["id"] for p in profs if p["name"] == login)
        def hb():
            return fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD", "level": 3, "charName": "c"})["cmd"]
        fl.hello({"pc": 1, "current": pid, "profiles": profs, "proxies": [], "classes": ["Hero"], "stage": "FIELD"})
        self.assertEqual(hb()["action"], "level")
        delay = spread_ms(fl.f["seed"], login, cur["end"] // DAY)
        clock.t = cur["end"] + delay - 500
        self.assertEqual(hb(), {"action": "idle", "reason": "closing"})                 # block is over, its delay is not
        clock.t = cur["end"] + delay
        self.assertEqual(hb(), {"action": "finish", "mode": "terminate", "reason": "off_shift"})
        fl.hold_set({"minutes": 120})                                               # 시험 모드: no close, and the seated account plays on
        self.assertEqual(hb()["action"], "level")
        fl.hold_set({"minutes": 0})
        self.assertEqual(hb(), {"action": "finish", "mode": "terminate", "reason": "off_shift"})
        # the server restarts long after the block ended: the close is spread again, counted from the restart, with the same delay
        clock.t = cur["end"] + 20 * 60_000
        farm2 = FarmStore(None, clock=clock); farm2.s = json.loads(json.dumps(farm.s))
        fl2 = Fleet(farm2)
        rep = lambda: fl2.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD", "level": 3, "charName": "c"})["cmd"]
        self.assertEqual(rep(), {"action": "idle", "reason": "closing"})
        clock.t += delay - 1
        self.assertEqual(rep()["action"], "idle")
        clock.t += 1
        self.assertEqual(rep()["action"], "finish")
        # a halt is not spread: every client closes on its next report
        clock.t = cur["end"] + 1
        fl.halt_set({"action": "halt"})
        self.assertEqual(hb()["reason"], "halt")

    def test_next_account_of_a_seat_never_starts_before_the_previous_one_had_time_to_close(self):
        farm, fl, clock = make(sessions=1, accounts=3)
        slot = fl._pc_slots(1)[0]
        key = "1-1"
        fl.f["pcs"]["1"]["web"] = 10 ** 15                                               # the computer stays online for this test
        ws = sorted(windows(fl._slot_seed(key), slot["offset"], clock.t, clock.t + 3 * DAY), key=lambda w: w[1])
        for (i1, s1, e1), (i2, s2, e2) in zip(ws, ws[1:]):
            clock.t = s2
            fl.f["issued"].clear()
            first = None
            for sec in range(0, 200):
                clock.t = s2 + sec * 1000
                if fl.web_launch():
                    first = clock.t
                    break
            self.assertIsNotNone(first)
            close = e1 + spread_ms(fl.f["seed"], slot["members"][i1], e1 // DAY)
            self.assertGreaterEqual(first, close)


class Rotation(unittest.TestCase):
    def _run(self, path=None):
        farm, fl, clock = make(sessions=1, accounts=3, path=path)
        cur = settle(fl, clock, left=2 * HOUR)
        login = fl._pc_slots(1)[0]["members"][cur["idx"]]
        profs = [{"id": 100 + i, "name": f"user{i}@mail.com", "running": False} for i in range(3)]
        pid = next(p["id"] for p in profs if p["name"] == login)
        fl.hello({"pc": 1, "current": pid, "profiles": profs, "proxies": [], "classes": ["Hero", "Bishop"], "stage": "LOGIN"})
        return farm, fl, clock, cur, login, pid

    def _hb(self, fl, pid, level, char="Abc"):
        return fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD", "level": level, "charName": char})["cmd"]

    def _to_wait(self, fl, pid):
        fl.report({"pc": 1, "event": "char_created", "account": pid, "charName": "Abc", "class": "Hero"})
        self.assertEqual(self._hb(fl, pid, 15)["action"], "rest")

    def test_three_shifts_tile_every_day_in_fixed_order(self):
        farm, fl, clock = make()
        slot = fl._pc_slots(1)[0]
        ws = sorted(windows(fl._slot_seed("1-1"), slot["offset"], clock.t, clock.t + 14 * DAY), key=lambda w: w[1])
        days = {}
        for i, s, e in ws:
            self.assertGreater(e - s, 5 * HOUR)
            self.assertLess(e - s, 10.5 * HOUR + 1)
            days.setdefault((s - slot["offset"]) // DAY, []).append(i)
        full = [v for d, v in sorted(days.items())][1:-1]
        self.assertTrue(all(v == [0, 1, 2] for v in full), full)                     # 3 shifts per seat per day, A B C
        for (i1, s1, e1), (i2, s2, e2) in zip(ws, ws[1:]):
            self.assertLessEqual(e1, s2)
            self.assertLessEqual(s2 - e1, 2 * fleet.GAP_MAX_MS)                       # also across midnight and across the week boundary

    def test_new_account_levels_waits_72h_then_is_on_again_with_a_new_character(self):
        farm, fl, clock, cur, login, pid = self._run()
        a = farm.s["accounts"][str(pid)]
        self.assertEqual(a["state"], "NEW")
        cmd = fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "LOGIN"})["cmd"]
        self.assertEqual((cmd["action"], cmd["needCreate"]), ("level", True))
        self.assertNotIn(cmd["class"], ("Bishop",))                                   # never a mage
        self._to_wait(fl, pid)
        self.assertEqual(a["state"], "WAIT")
        self.assertEqual(a["waitUntil"] - clock.t, 72 * HOUR)
        clock.t = cur["end"] + 61_000                                                 # block over: client closes, account idle
        self.assertEqual(self._hb(fl, pid, 15)["action"], "finish")
        self.assertEqual(a["activity"], "idle")
        clock.t = a["waitUntil"] - 1000
        fl.public_state("main")
        self.assertEqual(a["state"], "WAIT")
        clock.t += 1000
        fl.public_state("main")
        self.assertEqual((a["state"], a["needCreate"], a["cycles"]), ("ON", True, 1))
        settle2 = None
        for _ in range(3000):                                                         # its next block: a new character again
            c = fl._locate(fl._pc_slots(1)[0], clock.t)["cur"]
            if c and fl._pc_slots(1)[0]["members"][c["idx"]] == login and c["end"] - clock.t > HOUR:
                settle2 = c
                break
            clock.t += 60_000
        self.assertIsNotNone(settle2)
        cmd = fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "LOGIN"})["cmd"]
        self.assertEqual((cmd["action"], cmd["needCreate"]), ("level", True))

    def test_wait_account_runs_its_character_for_one_to_two_more_hours(self):
        farm, fl, clock, cur, login, pid = self._run()
        self._to_wait(fl, pid)
        cmd = self._hb(fl, pid, 16)
        self.assertEqual((cmd["action"], cmd["charName"]), ("rest", "Abc"))
        self.assertTrue(60 * 60_000 <= cmd["runUntil"] - clock.t <= 120 * 60_000)

    def test_client_that_died_during_a_rest_run_does_not_keep_the_account_in_wait_for_ever(self):
        farm, fl, clock, cur, login, pid = self._run()
        self._to_wait(fl, pid)
        a = farm.s["accounts"][str(pid)]
        self.assertEqual(a["activity"], "resting")                                    # ... and the client never reports again
        clock.t = a["waitUntil"] + 1
        fl.public_state("main")
        self.assertEqual((a["state"], a["activity"]), ("ON", "idle"))

    def test_72h_timer_ends_wait_at_that_moment_also_in_a_rest_run(self):
        """Owner, 2026-12-08: 72 h after the first 기량 reached 15 the CHALLENGE WEEK starts right then, not after the rest-run."""
        farm, fl, clock, cur, login, pid = self._run()
        self._to_wait(fl, pid)
        a = farm.s["accounts"][str(pid)]
        a["waitUntil"] = clock.t + 1000                                               # the timer ends in the middle of the rest-run
        clock.t += 5000
        self.assertEqual(self._hb(fl, pid, 16)["action"], "level")
        self.assertEqual(a["state"], "ON")

    def test_time_jumps_forward_and_back(self):
        farm, fl, clock, cur, login, pid = self._run()
        self._to_wait(fl, pid)
        a = farm.s["accounts"][str(pid)]
        t0 = clock.t
        clock.t += 10 * DAY                                                           # the server slept / its clock jumped ahead
        fl.public_state("main")
        self.assertEqual(a["state"], "ON")
        loc_far = fl._locate(fl._pc_slots(1)[0], clock.t)
        self.assertEqual(loc_far, fleet.locate(fl._slot_seed("1-1"), fl._pc_slots(1)[0]["offset"], clock.t))
        clock.t = t0 - 3 * DAY                                                        # ... and back: the schedule is a pure function of the time
        self.assertEqual(fl._locate(fl._pc_slots(1)[0], clock.t), fleet.locate(fl._slot_seed("1-1"), fl._pc_slots(1)[0]["offset"], clock.t))
        self.assertEqual(a["state"], "ON")                                            # nothing is un-done by a clock that went back

    def test_restart_keeps_schedule_seats_and_the_wait_timer(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "farm_state.json")
        farm, fl, clock, cur, login, pid = self._run(path)
        self._to_wait(fl, pid)
        until = farm.s["accounts"][str(pid)]["waitUntil"]
        farm.flush_now()
        raw = open(path, encoding="utf-8").read()
        farm2 = FarmStore(path, clock=clock)
        fl2 = Fleet(farm2)
        self.assertEqual(fl2.f["slots"], json.loads(raw)["fleet"]["slots"])
        self.assertEqual(fl2._locate(fl2._pc_slots(1)[0], clock.t), fl._locate(fl._pc_slots(1)[0], clock.t))
        a = farm2.s["accounts"][str(pid)]
        self.assertEqual((a["state"], a["waitUntil"]), ("WAIT", until))
        clock.t = until + 1
        fl2.public_state("main")
        self.assertEqual(a["state"], "ON")

    def test_state_saved_by_an_older_version_loads(self):
        farm = FarmStore(None, clock=Clock())
        farm.s["fleet"] = {"seed": "abc", "pcs": {"1": {"sessions": 1, "lastSeen": None}}, "roster": {"a": {"login": "a", "proxy": "", "profileId": None, "match": "none"}},
                           "order": ["a"], "groups": [{"id": 1, "bundle": 1, "accounts": ["a"], "proxy": ""}],
                           "prov": {"on": False, "pc": 1, "type": "socks5", "left": 0, "done": 0, "times": [], "err": ""}}
        fl = Fleet(farm)
        fl.ensure_pc(1)
        st = fl.public_state("all")
        self.assertEqual(st["agent"], "never")
        self.assertFalse(fl.f["autoRefill"])
        self.assertEqual(fl._prov_status()["refill"], 0)
        self.assertEqual(fl.web_sync({"computers": [], "profiles": [], "complete": True})["launch"], [])


class Prov(unittest.TestCase):
    def _fl(self, accounts=9, proxies=4, groups=2):
        clock = Clock()
        farm = FarmStore(None, clock=clock)
        store = SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok")
        fl = Fleet(farm, store)
        fl.set_pc({"pc": 1, "sessions": 3})
        fl.secrets_import({"accounts": [{"id": f"acc{i}", "pw": f"PW{i}"} for i in range(accounts)],
                           "proxies": [{"ip": f"10.0.0.{i}", "port": "80", "user": f"pu{i}", "pw": f"PXPW{i}"} for i in range(proxies)]})
        self.assertTrue(fl.group_action({"action": "create", "b1": groups})["ok"])
        return farm, fl, clock, store

    def _next(self, fl, clock):
        for _ in range(40):
            ops = fl._ops(1)
            if ops:
                return ops[0]
            clock.t += 5000
        return None

    def _create_all(self, fl, clock, start=300):
        n = 0
        while True:
            op = self._next(fl, clock)
            if not op or op["op"] != "create":
                return n
            fl.report({"pc": 1, "event": "op_result", "op": "create", "login": op["login"], "ok": True, "profileId": start + n})
            n += 1

    def test_requests_to_the_tower_are_never_closer_than_the_gap(self):
        farm, fl, clock, store = self._fl()
        fl.prov_set({"action": "start", "pc": 1, "count": 2, "type": "socks5"})
        times = []
        for _ in range(400):
            ops = fl._ops(1)
            if ops:
                times.append(clock.t)
                fl.f["roster"][ops[0]["login"]].update(profileId=700 + len(times), match="ok")      # (answered at once)
            clock.t += 1000
        self.assertEqual(len(times), 6)
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertGreaterEqual(min(gaps), fleet.PROV_GAP_MIN_MS)
        self.assertLessEqual(max(gaps), fleet.PROV_GAP_MAX_MS + 1000)
        self.assertGreater(len(set(gaps)), 2)

    def test_a_name_that_exists_in_violet_or_belongs_to_another_account_is_never_reused(self):
        farm, fl, clock, store = self._fl(groups=1)
        g = fl.f["groups"][0]
        fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})
        self.assertEqual(self._create_all(fl, clock), 3)
        old = g["accounts"][0]
        self.assertEqual(fl.f["roster"][old]["profName"], "1-1-A")
        # the first account is banned and deleted; a spare takes its place. Violet still has the profile "1-1-A" of the old account.
        fl.hello({"pc": 1, "profiles": [{"id": 300 + i, "name": f"1-1-{c}", "running": False} for i, c in enumerate("ABC")], "proxies": [], "classes": [], "stage": "FIELD"})
        fl.mark({"target": "accounts", "items": [old], "bad": True})
        fl.group_action({"action": "delete_bad", "id": g["id"]})
        fl.group_action({"action": "fill", "id": g["id"]})
        fl.chain_action({"action": "release_proxy", "proxy": g["proxy"]})              # the admin lets the group go on (no profile is made
        fl.chain_action({"action": "unhold", "id": g["id"]})                            # for a held group or on a quarantined proxy)
        new = [x for x in g["accounts"] if fl.f["roster"][x].get("profileId") is None][0]
        fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})
        op = self._next(fl, clock)
        self.assertEqual(op["login"], new)
        self.assertEqual(op["name"], "1-1-D")                                # not A (old account's profile), not B / C (the other two)
        clock.t += fleet.LAUNCH_RETRY_MS + 1                                 # no answer: asked again under the SAME name
        self.assertEqual(self._next(fl, clock)["name"], "1-1-D")

    def test_names_seen_on_the_site_are_avoided_too(self):
        farm, fl, clock, store = self._fl(groups=1)
        fl.web_sync({"computers": [], "profiles": [{"name": "1-1-a"}, {"name": "1-1-B"}], "complete": True})
        fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})
        names = []
        for _ in range(3):
            op = self._next(fl, clock)
            names.append(op["name"])
            fl.report({"pc": 1, "event": "op_result", "op": "create", "login": op["login"], "ok": True, "profileId": 400 + len(names)})
        self.assertEqual(names, ["1-1-C", "1-1-D", "1-1-E"])

    def test_reported_profile_id_of_another_account_is_not_linked(self):
        farm, fl, clock, store = self._fl(groups=1)
        fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})
        op1 = self._next(fl, clock)
        fl.report({"pc": 1, "event": "op_result", "op": "create", "login": op1["login"], "ok": True, "profileId": 500})
        op2 = self._next(fl, clock)
        fl.report({"pc": 1, "event": "op_result", "op": "create", "login": op2["login"], "ok": True, "profileId": 500})
        self.assertIsNone(fl.f["roster"][op2["login"]]["profileId"])
        self.assertIn("이미 다른 계정", fl._prov_status()["err"])

    def test_a_profile_that_keeps_failing_is_left_alone_and_does_not_block_the_rest(self):
        farm, fl, clock, store = self._fl(groups=1)
        fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})
        seen = {}
        for _ in range(60):
            op = self._next(fl, clock)
            if not op:
                break
            seen[op["login"]] = seen.get(op["login"], 0) + 1
            first = op["login"] == fl.f["groups"][0]["accounts"][0]
            fl.report({"pc": 1, "event": "op_result", "op": "create", "login": op["login"], "ok": not first, "profileId": 600 + len(seen), "error": "invalid"})
            clock.t += fleet.LAUNCH_RETRY_MS
        bad = fl.f["groups"][0]["accounts"][0]
        self.assertEqual(seen[bad], fleet.PROV_MAX_TRY)
        self.assertEqual(sorted(seen), sorted(fl.f["groups"][0]["accounts"]))
        self.assertFalse(fl.f["prov"]["on"])
        self.assertNotIn("PW", json.dumps(farm.s))


class AutoRefill(unittest.TestCase):
    _fl = Prov._fl
    _next = Prov._next
    _create_all = Prov._create_all

    def test_off_by_default_nothing_moves(self):
        farm, fl, clock, store = self._fl()
        g = fl.f["groups"][0]
        before = list(g["accounts"])
        fl.mark({"target": "accounts", "items": [before[0]], "bad": True})
        self.assertEqual(g["accounts"], before)
        self.assertEqual(fl._group_state(g), "hold")
        fl.chain_action({"action": "unhold", "id": g["id"]})
        self.assertEqual(g["accounts"], before)
        self.assertEqual(fl._group_state(g), "ban")

    def test_banned_account_is_replaced_and_the_new_one_gets_its_profile(self):
        farm, fl, clock, store = self._fl()                          # 9 accounts: 2 groups + 3 spares
        fl.prov_set({"action": "start", "pc": 1, "count": 2, "type": "socks5", "settings": "Classic"})
        self.assertEqual(self._create_all(fl, clock), 6)
        clock.t += fleet.PROV_GAP_MAX_MS
        self.assertIsNone(self._next(fl, clock))
        self.assertFalse(fl.f["prov"]["on"])                         # the asked groups are done ...
        self.assertTrue(fl.group_action({"action": "auto", "on": True})["autoRefill"])
        g = sorted(fl.f["groups"], key=lambda g: g["n"])[0] if False else fl.f["groups"][0]
        victim = g["accounts"][1]
        r = fl.web_sync({"computers": [{"name": "1", "online": True}], "complete": True,
                         "profiles": [{"name": fl.f["roster"][victim]["profName"], "banned": True, "ban": "Game account blocked"}]})
        self.assertEqual(r["marked"], 1)
        self.assertIn(victim, g["accounts"])                         # a ban is the admin's to look at first: held, nothing swapped in
        self.assertEqual(fl._group_state(g), "hold")
        self.assertIsNone(next((k for k, s in fl.f["slots"].items() if s.get("group") == g["id"]), None))
        old_proxy = g["proxy"]
        fl.chain_action({"action": "unhold", "id": g["id"]})         # released: now auto refill repairs it (account and quarantined proxy)
        self.assertNotIn(victim, g["accounts"])                      # out of the group, still registered and marked
        self.assertNotEqual(g["proxy"], old_proxy)
        self.assertTrue(fl._quarantined(old_proxy))
        for x in g["accounts"]:
            fl.f["roster"][x].pop("proxyFix", None)                  # (the proxy change of the old profiles is covered by its own test)
        self.assertTrue(fl.f["roster"][victim]["bad"])
        self.assertEqual(len(g["accounts"]), 3)
        self.assertEqual(fl._group_state(g), "ok")
        self.assertIsNotNone(next((k for k, s in fl.f["slots"].items() if s.get("group") == g["id"]), None))   # the seat keeps running
        new = [x for x in g["accounts"] if fl.f["roster"][x].get("profileId") is None]
        self.assertEqual(len(new), 1)
        op = self._next(fl, clock)                                   # ... but the refilled group still gets its missing profile
        self.assertEqual((op["op"], op["login"], op["settings"]), ("create", new[0], "Classic"))
        self.assertEqual(op["proxy"]["ip"], g["proxy"].rpartition(":")[0])
        self.assertNotIn(op["name"], [fl.f["roster"][x].get("profName") for x in fl.f["roster"] if x != new[0]])
        fl.report({"pc": 1, "event": "op_result", "op": "create", "login": new[0], "ok": True, "profileId": 900})
        clock.t += fleet.PROV_GAP_MAX_MS
        self.assertIsNone(self._next(fl, clock))
        self.assertEqual(fl._prov_status()["refill"], 0)
        self.assertTrue(any("자동 보충" in e["msg"] for e in fl.f["audit"]))

    def test_refilled_group_waits_when_provisioning_was_stopped(self):
        farm, fl, clock, store = self._fl()
        fl.group_action({"action": "auto", "on": True})
        g = fl.f["groups"][0]
        fl.mark({"target": "accounts", "items": [g["accounts"][0]], "bad": True})
        fl.chain_action({"action": "unhold", "id": g["id"]})
        self.assertEqual(len(g["accounts"]), 3)
        self.assertIsNone(self._next(fl, clock))                     # never started: PC / proxy type unknown, nothing is created
        fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})
        fl.prov_set({"action": "stop"})
        self.assertIsNone(self._next(fl, clock))                     # stopped by hand stays stopped

    def test_banned_proxy_is_swapped_and_existing_profiles_are_queued_for_the_new_one(self):
        farm, fl, clock, store = self._fl()
        fl.prov_set({"action": "start", "pc": 1, "count": 2, "type": "http"})
        self.assertEqual(self._create_all(fl, clock), 6)
        fl.group_action({"action": "auto", "on": True})
        g = fl.f["groups"][0]
        old = g["proxy"]
        ids = {fl.f["roster"][x]["profileId"] for x in g["accounts"]}
        fl.hello({"pc": 1, "profiles": [{"id": 300 + i, "name": f"p{i}", "running": False, "proxyId": 1} for i in range(6)],
                  "proxies": [{"id": 1, "name": "old", "ip": old.split(":")[0], "port": 80}], "classes": [], "stage": "FIELD"})
        fl.mark({"target": "proxies", "items": [old], "bad": True})
        self.assertNotEqual(g["proxy"], old)
        self.assertEqual(fl._group_state(g), "ok")
        self.assertEqual(fl.public_state("main")["alerts"].get("proxyFix"), 3)
        got = []
        for _ in range(3):
            clock.t += fleet.PROV_GAP_MAX_MS
            op = self._next(fl, clock)
            self.assertEqual((op["op"], op["proxy"]["ip"], op["proxy"]["type"]), ("proxy", g["proxy"].split(":")[0], "http"))
            self.assertTrue(op["proxy"]["pw"].startswith("PXPW"))
            got.append(op["profile"])
            fl.report({"pc": 1, "event": "op_result", "op": "proxy", "login": op["login"], "ok": True})
        self.assertEqual(set(got), ids)
        clock.t += fleet.PROV_GAP_MAX_MS
        self.assertIsNone(self._next(fl, clock))
        self.assertNotIn("proxyFix", fl.public_state("main")["alerts"])
        self.assertNotIn("PXPW", json.dumps(farm.s))                 # the proxy login went out in the op only

    def test_no_spares_leaves_the_group_short_and_no_refill_during_a_halt(self):
        farm, fl, clock, store = self._fl(accounts=6)
        fl.group_action({"action": "auto", "on": True})
        g = fl.f["groups"][0]
        fl.mark({"target": "accounts", "items": [g["accounts"][0]], "bad": True})
        fl.chain_action({"action": "unhold", "id": g["id"]})
        self.assertEqual((len(g["accounts"]), fl._group_state(g)), (2, "short"))     # no spare account: stays short
        farm, fl, clock, store = self._fl()
        fl.group_action({"action": "auto", "on": True})
        fl.halt_set({"action": "halt"})
        g = fl.f["groups"][0]
        before = list(g["accounts"])
        fl.mark({"target": "accounts", "items": [before[0]], "bad": True})
        self.assertEqual(g["accounts"], before)                      # spares are not spent while everything is stopped
        fl.halt_set({"action": "resume"})
        fl.chain_action({"action": "unhold", "id": g["id"]})
        self.assertNotIn(before[0], g["accounts"])


class ExistingProfilesProxy(unittest.TestCase):
    """Profiles made on the Violet site (Bulk From Bank): the dashboard links them, groups them and puts each group's proxy on them."""
    def test_group_proxies_go_onto_the_linked_profiles_quickly_when_violet_has_them(self):
        clock = Clock()
        farm = FarmStore(None, clock=clock)
        fl = Fleet(farm, SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok"))
        fl.set_pc({"pc": 1, "sessions": 3})
        fl.secrets_import({"accounts": [{"id": f"acc{i}", "pw": f"PW{i}"} for i in range(9)],
                           "proxies": [{"ip": f"10.0.0.{i}", "port": "80"} for i in range(4)]})
        profs = [{"id": 500 + i, "name": f"acc{i}", "running": False, "proxyId": None} for i in range(7)]     # acc7, acc8 have no profile
        hello = {"pc": 1, "role": "tower", "profiles": profs, "proxies": [{"id": 10 + i, "name": "", "ip": f"10.0.0.{i}", "port": 80} for i in range(3)],
                 "classes": [], "stage": "FIELD"}
        fl.hello(dict(hello))
        self.assertTrue(fl.group_action({"action": "create", "b1": 2})["ok"])
        grouped = [a for g in fl.f["groups"] for a in g["accounts"]]
        self.assertTrue(all(fl.f["roster"][a].get("profileId") is not None for a in grouped))           # linked accounts are grouped first
        self.assertEqual({g["proxy"] for g in fl.f["groups"]} <= {f"10.0.0.{i}:80" for i in range(3)}, True)   # proxies Violet has first
        self.assertEqual(fl.pxapply_set({"action": "start", "pc": 1, "type": "bad"})["error"][:5], "pc >=")
        self.assertEqual(fl.pxapply_set({"action": "start", "pc": 1, "type": "socks5"}), {"ok": True})
        v = fl._pxapply_view()
        self.assertEqual((v["members"], v["linked"], v["ok"], v["left"], v["missing"]), (6, 6, 0, 6, 0))
        got, times = [], []
        for _ in range(200):
            ops = [o for o in fl._ops(1) if o["op"] == "proxy"]
            if ops:
                op = ops[0]
                times.append(clock.t)
                gp = next(g["proxy"] for g in fl.f["groups"] if op["login"] in g["accounts"])
                self.assertEqual(op["proxy"]["ip"] + ":" + str(op["proxy"]["port"]), gp)
                got.append(op["login"])
                fl.report({"pc": 1, "event": "op_result", "op": "proxy", "login": op["login"], "ok": True})
                for p in profs:
                    if p["name"] == op["login"]:
                        p["proxyId"] = next(x["id"] for x in hello["proxies"] if f"{x['ip']}:80" == gp)
            if len(got) == 6:
                break
            clock.t += 1000
        self.assertEqual(sorted(got), sorted(grouped))
        self.assertTrue(all(b - a >= fleet.PXSET_GAP_MIN_MS for a, b in zip(times, times[1:])))
        self.assertLess(times[-1] - times[0], 5 * fleet.PXSET_GAP_MAX_MS + 1)                          # 3-8 s apart, not the 15-75 s creation pace
        fl.hello(dict(hello))
        self.assertEqual(fl._pxapply_view()["ok"], 6)
        clock.t += 60_000
        self.assertEqual([o for o in fl._ops(1) if o["op"] == "proxy"], [])
        fl.pxapply_set({"action": "stop"})
        self.assertFalse(fl._pxapply_view()["on"])


class GroupsFromProfiles(unittest.TestCase):
    def test_selected_profiles_become_groups_take_group_names_and_get_the_proxies(self):
        clock = Clock()
        farm = FarmStore(None, clock=clock)
        fl = Fleet(farm, SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok"))
        fl.set_pc({"pc": 1, "sessions": 3})
        fl.secrets_import({"accounts": [{"id": f"acc{i}", "pw": f"PW{i}"} for i in range(8)],
                           "proxies": [{"ip": f"10.0.0.{i}", "port": "80"} for i in range(4)]})
        profs = [{"id": 500 + i, "name": f"acc{i}", "running": False, "proxyId": None, "game": "classic"} for i in range(8)]
        fl.hello({"pc": 1, "role": "tower", "profiles": profs, "proxies": [{"id": 10 + i, "name": "", "ip": f"10.0.0.{i}", "port": 80} for i in range(4)],
                  "classes": [], "stage": "FIELD", "profilesCut": True})
        self.assertEqual(fl.group_action({"action": "create", "ids": [999]})["error"], "no linked profiles")
        r = fl.group_action({"action": "create", "ids": [507, 506, 505, 504, 503, 502, 501], "bundle": 10, "rename": True, "proxy": True, "pc": 1, "type": "socks5"})
        self.assertEqual((r["ok"], r["created"], r["left"], r["rename"], r["proxy"]), (True, 2, 1, {"queued": 6}, {"ok": True}))
        g1, g2 = sorted(fl.f["groups"], key=lambda g: g["n"])
        self.assertEqual((g1["accounts"], g2["accounts"]), (["acc7", "acc6", "acc5"], ["acc4", "acc3", "acc2"]))     # in the order chosen
        ops = []
        for _ in range(40):
            ops += [o for o in fl._ops(1, True, True) if o["op"] == "update"]
            clock.t += 1200
        names = {o["profile"]: o["name"] for o in ops}
        self.assertEqual((names[507], names[506], names[505], names[504]), ("1-1-A", "1-1-B", "1-1-C", "1-2-A"))   # renamed even on a cut list
        self.assertTrue(fl._pxapply_view()["on"])
        self.assertEqual(fl.group_action({"action": "create", "ids": [507, 506, 505]})["error"], "no linked profiles")   # already grouped


    def test_bank_profiles_with_no_dashboard_account_still_make_groups(self):
        clock = Clock()
        farm = FarmStore(None, clock=clock)
        fl = Fleet(farm, SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok"))
        fl.set_pc({"pc": 1, "sessions": 3})
        fl.secrets_import({"accounts": [], "proxies": [{"ip": f"10.0.0.{i}", "port": "80"} for i in range(3)]})
        profs = [{"id": 39559 + i, "name": "pr***@yahoo.com", "running": False, "proxyId": None, "game": "classic"} for i in range(6)]
        profs.append({"id": 19941, "name": "타워", "running": True, "proxyId": None, "game": "classic"})
        fl.hello({"pc": 1, "role": "tower", "current": 19941, "profiles": profs, "proxies": [], "classes": [], "stage": "FIELD", "profilesCut": True})
        rows = {r["id"]: r for r in fl.pm.view(clock.t)["rows"]}
        self.assertTrue(rows[19941].get("tower"))
        r = fl.group_action({"action": "create", "ids": [19941] + [39559 + i for i in range(6)], "rename": True})
        self.assertEqual((r["ok"], r["created"], r["left"]), (True, 2, 0))
        self.assertEqual(len(fl.f["roster"]), 6)          # the tower is never an account
        g = sorted(fl.f["groups"], key=lambda g: g["n"])[0]
        self.assertEqual([fl.f["roster"][x]["profileId"] for x in g["accounts"]], [39559, 39560, 39561])
        fl.hello({"pc": 1, "role": "tower", "current": 19941, "profiles": profs[3:], "proxies": [], "classes": [], "stage": "FIELD", "profilesCut": True})
        self.assertEqual(fl.f["roster"][g["accounts"][0]]["profileId"], 39559)    # kept even when a cut list leaves it out

    def test_a_bank_account_added_later_takes_the_place_of_its_profile_only_entry(self):
        clock = Clock()
        fl = Fleet(FarmStore(None, clock=clock), SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok"))
        fl.set_pc({"pc": 1, "sessions": 1})
        fl.secrets_import({"accounts": [], "proxies": [{"ip": "10.0.0.1", "port": "80"}]})
        names = ["pr***@yahoo.com", "co***@yahoo.com", "co***@yahoo.com"]
        profs = [{"id": 1 + i, "name": n, "running": False, "proxyId": None, "game": "classic"} for i, n in enumerate(names)]
        hi = lambda: fl.hello({"pc": 1, "role": "tower", "profiles": profs, "proxies": [], "classes": [], "stage": "FIELD"})
        hi()
        self.assertTrue(fl.group_action({"action": "create", "ids": [1, 2, 3]})["ok"])
        fl.secrets_import({"accounts": [{"id": "prime@yahoo.com", "pw": "x"}, {"id": "cobra@yahoo.com", "pw": "y"}]})
        hi()
        g = fl.f["groups"][0]
        self.assertEqual(g["accounts"][0], "prime@yahoo.com")             # one fit: merged into the group seat
        self.assertEqual(fl.f["roster"]["prime@yahoo.com"]["profileId"], 1)
        self.assertNotIn("pr***@yahoo.com #1", fl.f["roster"])
        self.assertIsNone(fl.f["roster"]["cobra@yahoo.com"].get("profileId"))   # two fit: never guessed
        self.assertEqual(fl.f["roster"]["cobra@yahoo.com"]["match"], "ambiguous")      # and never gets a second Violet profile
        self.assertEqual(len(fl.f["roster"]), 4)
        self.assertEqual(len({fl.f["roster"][x]["profileId"] for x in g["accounts"]}), 3)
        ck = fl.pm.view(clock.t)["check"]
        self.assertEqual((ck["bankUnsure"], ck["profileNoBank"]), (["cobra@yahoo.com"], 2))
        self.assertEqual(ck["poolNotInViolet"], ["10.0.0.1:80"])

    def test_profiles_past_the_cut_come_from_the_accounts_list_and_can_be_grouped(self):
        clock = Clock()
        fl = Fleet(FarmStore(None, clock=clock), SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok"))
        fl.set_pc({"pc": 1, "sessions": 1})
        fl.secrets_import({"accounts": [], "proxies": [{"ip": "10.0.0.1", "port": "80"}]})
        profs = [{"id": 1, "name": "a***@x.com", "running": False, "proxyId": None, "game": "classic"}]
        extra = [{"id": 900 + i, "name": f"b{i}***@x.com", "running": False} for i in range(3)] + [{"id": 1, "name": "dup", "running": False}]
        fl.hello({"pc": 1, "role": "tower", "profiles": profs, "profilesCut": True, "profilesExtra": extra, "classes": [], "stage": "FIELD",
                  "proxies": [{"id": 7, "name": "", "ip": "10.0.0.1", "port": 80}]})
        self.assertEqual(sorted(p["id"] for p in fl.f["profiles"]), [1, 900, 901, 902])
        self.assertTrue({r["id"]: r for r in fl.pm.view(clock.t)["rows"]}[900].get("extra"))
        r = fl.group_action({"action": "create", "ids": [900, 901, 902]})
        self.assertTrue(r["ok"])
        login = fl.f["groups"][0]["accounts"][0]
        fl._op_result(1, {"op": "proxy", "ok": True, "login": login})
        self.assertEqual(fl.f["extraPx"]["900"], 7)
        fl.hello({"pc": 1, "role": "tower", "profiles": profs, "profilesCut": True, "profilesExtra": extra, "classes": [], "stage": "FIELD"})
        self.assertEqual(next(p for p in fl.f["profiles"] if p["id"] == 900)["proxyId"], 7)    # remembered across lists

    def test_the_browser_agent_takes_only_what_the_tower_cannot_and_never_before_launches(self):
        clock = Clock()
        fl = Fleet(FarmStore(None, clock=clock), SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok"))
        fl.set_pc({"pc": 1, "sessions": 2})
        fl.secrets_import({"accounts": [], "proxies": [{"ip": "10.0.0.1", "port": "80"}, {"ip": "10.0.0.2", "port": "80"}]})
        profs = [{"id": 10 + i, "name": f"p{i}", "running": False, "proxyId": None, "game": "classic"} for i in range(6)]
        vpx = [{"id": 7, "name": "a", "ip": "10.0.0.1", "port": 80}, {"id": 8, "name": "b", "ip": "10.0.0.2", "port": 80}]
        tower = lambda: fl.hello({"pc": 1, "role": "tower", "profiles": profs, "proxies": vpx, "classes": [], "stage": "FIELD", "ctl": 10})
        tower()
        self.assertTrue(fl.group_action({"action": "create", "ids": [10, 11, 12, 13, 14, 15], "rename": False})["ok"])
        fl.pxapply_set({"action": "start", "pc": 1, "type": "socks5"})
        web = [{"name": f"p{i}", "email": "", "proxy": ""} for i in range(6)] + [{"name": "p5", "email": "", "proxy": ""}]
        sync = lambda: fl.web_sync({"computers": [{"name": "1", "online": True}], "profiles": web, "complete": True})
        self.assertEqual(sync()["proxy"], [])                                   # the tower is on: it goes first
        login0 = next(l for l, e in fl.f["roster"].items() if e["profileId"] == 10)
        for _ in range(2):
            fl._op_result(1, {"op": "proxy", "ok": False, "login": login0, "error": "failed"})
        self.assertEqual([x["profile"] for x in fl.web_sync({"ask": True})["proxy"]], ["p0"])   # the tower failed twice on it
        clock.t += 61_000                                                     # the tower went quiet
        first = fl.web_sync({"ask": True})                                    # the 5 s look hands out due launches first (#157)
        self.assertTrue(first["launch"]); self.assertEqual(first["proxy"], [])
        launched = {x["profile"] for x in first["launch"]}
        tasks = fl.web_sync({"ask": True})["proxy"]
        self.assertTrue(1 <= len(tasks) <= 3)                                 # a few per look
        self.assertFalse(launched & {x["profile"] for x in tasks})            # a Launch just handed out: not its card's Edit form now
        self.assertNotIn("p5", [x["profile"] for x in tasks])                 # two cards with that name: never
        fl.f["forceLaunch"].append({"t": clock.t, "pc": 1, "profile": "p4", "login": "x"})
        r = fl.web_sync({"ask": True})
        self.assertTrue(r["launch"]) ; self.assertEqual(r["proxy"], [])       # launches first: no proxy work in that reply
        bad = tasks[0]
        fl.web_sync({"ask": True, "pxDone": [{"login": x["login"], "proxy": x["proxy"], "ok": x is not bad, "error": "proxy:nooption"} for x in tasks]})
        self.assertTrue(all(not fl.f["roster"][x["login"]].get("proxyFix") for x in tasks[1:]))
        self.assertEqual(fl.f["roster"][bad["login"]]["pxWebFail"], 1)

    def test_preflight_lists_what_is_missing_then_turns_ready(self):
        clock = Clock()
        fl = Fleet(FarmStore(None, clock=clock), SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok"))
        row = lambda k: next(r for r in fl.public_state("main")["preflight"] if r["k"] == k)
        self.assertEqual([row(k)["ok"] for k in ("tower", "agent", "groups", "profiles", "quests")], [False, False, False, False, None])
        fl.set_pc({"pc": 1, "sessions": 1})
        fl.secrets_import({"accounts": [], "proxies": [{"ip": "10.0.0.1", "port": "80"}]})
        profs = [{"id": 10 + i, "name": f"p{i}", "running": False, "proxyId": 7, "game": "classic"} for i in range(3)]
        hi = lambda ctl: fl.hello({"pc": 1, "role": "tower", "current": 99, "profiles": profs, "classes": [], "stage": "FIELD", "ctl": ctl,
                                   "proxies": [{"id": 7, "name": "", "ip": "10.0.0.1", "port": 80}],
                                   "settingsProfiles": ["워커", "전사", "씨프", "어쌔신", "궁수", "생성-전사", "생성-씨프", "생성-어쌔신", "생성-궁수"]})
        hi(10)
        self.assertIn("옛 버전", row("tower")["text"])
        hi(11)
        self.assertTrue(fl.group_action({"action": "create", "ids": [10, 11, 12], "rename": False})["ok"])
        fl.web_sync({"ask": True})
        self.assertEqual([row(k)["ok"] for k in ("halt", "tower", "agent", "groups", "seats", "linked", "proxy", "profiles")], [True] * 8)
        profs[0]["proxyId"] = None
        hi(11)
        self.assertIn("안 달린 프로필 1개", row("proxy")["text"])
        fl.set_pc({"pc": 1, "sessions": 0})
        self.assertFalse(row("seats")["ok"])

    def test_violet_proxies_join_the_group_pool(self):
        fl = Fleet(FarmStore(None, clock=Clock()), None)
        self.assertEqual(fl.set_proxy_pool({"from": "violet"})["error"], "no violet proxy list")
        fl.set_pc({"pc": 1, "sessions": 1})
        fl.hello({"pc": 1, "role": "tower", "profiles": [], "classes": [], "stage": "FIELD",
                  "proxies": [{"id": 1, "name": "", "ip": "1.2.3.4", "port": 80}, {"id": 2, "name": "", "ip": "5.6.7.8", "port": 81, "managed": True}]})
        r = fl.set_proxy_pool({"from": "violet"})
        self.assertEqual((r["added"], fl.f["proxyPool"]), (1, ["1.2.3.4:80"]))     # a Violet-offered (managed) proxy only fits its own account


class Secrets(unittest.TestCase):
    def test_a_failed_write_does_not_disable_the_store_for_good(self):
        d = tempfile.mkdtemp()
        store = SecretStore(os.path.join(d, "sub", "secrets.enc"), "tok")          # the folder does not exist: the write fails
        self.assertIn("error", store.put([{"id": "a", "pw": "p"}], []))
        self.assertTrue(store.ready)
        self.assertIn("write failed", store.counts()["error"])
        os.makedirs(os.path.join(d, "sub"))
        self.assertTrue(store.put([{"id": "a", "pw": "p"}], []).get("ok"))
        self.assertIsNone(store.counts()["error"])
        self.assertEqual(SecretStore(os.path.join(d, "sub", "secrets.enc"), "tok").account_credentials("a")["pw"], "p")

    def test_wrong_key_stays_fatal_and_never_overwrites_the_file(self):
        d = tempfile.mkdtemp(); path = os.path.join(d, "secrets.enc")
        SecretStore(path, "tok").put([{"id": "a", "pw": "p"}], [])
        raw = open(path, "rb").read()
        other = SecretStore(path, "other-key")
        self.assertFalse(other.ready)
        self.assertIn("error", other.put([{"id": "b", "pw": "p"}], []))
        self.assertEqual(open(path, "rb").read(), raw)

    def test_a_bare_proxy_line_keeps_the_stored_login(self):
        store = SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok")
        store.put([], [{"label": "1.1.1.1:80", "user": "u", "pw": "p"}])
        store.put([], [{"label": "1.1.1.1:80", "user": "", "pw": ""}, {"label": "2.2.2.2:80", "user": "", "pw": ""}])
        self.assertEqual(store.proxy_credentials("1.1.1.1:80"), {"user": "u", "pw": "p"})
        store.put([], [{"label": "1.1.1.1:80", "user": "u2", "pw": "p2"}])
        self.assertEqual(store.proxy_credentials("1.1.1.1:80")["user"], "u2")


if __name__ == "__main__":
    unittest.main()
