"""기존 프로필 관리 (profmgr.py): name patterns / uniqueness / preview, op generation and rate limiting, running profiles,
verification against the next profile list, roster link, undo. Run: python3 tests/farm/test_profmgr.py"""
import json, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from farm import FarmStore
from fleet import Fleet
import profmgr
from profmgr import pattern_names, name_problem, is_masked


class Clock:
    def __init__(self, t=1_700_000_000_000):
        self.t = t
    def __call__(self):
        return self.t


def prof(i, name=None, **kw):
    return {"id": i, "name": name or f"old{i}", "running": False, "proxyId": None, "game": "classic", "settingsId": None, **kw}


PROXIES = [{"id": 1, "name": "a", "ip": "1.1.1.1", "port": 1080}, {"id": 2, "name": "b", "ip": "2.2.2.2", "port": 1080},
           {"id": 3, "name": "c", "ip": "3.3.3.3", "port": 1080}, {"id": 9, "name": "violet", "ip": "9.9.9.9", "port": 9, "managed": True}]
SETTINGS = [{"id": 7, "name": "Classic base"}, {"id": 8, "name": "Hero"}]


def make(profiles=None, n=6):
    clock = Clock()
    fl = Fleet(FarmStore(None, clock=clock))
    world = {"profiles": profiles if profiles is not None else [prof(100 + i) for i in range(n)]}
    def hello(ctl=2, **extra):
        return fl.hello({"pc": 1, "current": 1, "profiles": json.loads(json.dumps(world["profiles"])), "proxies": PROXIES, "settingsList": SETTINGS,
                         "settingsProfiles": [s["name"] for s in SETTINGS], "classes": [], "stage": "FIELD", **({"ctl": ctl} if ctl else {}), **extra})
    hello()
    return fl, clock, world, hello


def violet_apply(world, op):
    """What Violet would do with one `update` op."""
    for p in world["profiles"]:
        if p["id"] == op["profile"]:
            if "name" in op:
                p["name"] = op["name"] if op["name"] != "" else op.get("after", "ab***@mail.com")
            if "proxyId" in op:
                p["proxyId"] = op["proxyId"] or None
            if "settingsId" in op:
                p["settingsId"] = op["settingsId"] or None


def beat(fl, clock, ms=1100):
    clock.t += ms
    return [o for o in fl.report({"pc": 1, "event": "heartbeat", "ctl": 2})["ops"] if o["op"] == "update"]


def answer(fl, op, ok=True, error=None):
    return fl.report({"pc": 1, "event": "op_result", "op": "update", "id": op["id"], "profile": op["profile"], "ok": ok, "error": error, "ctl": 2})


def run(fl, clock, world, hello, steps=60, outcome=None):
    """Drive the whole loop: ops out, Violet applies them, results in, fresh list."""
    sent = []
    for _ in range(steps):
        ops = beat(fl, clock)
        for op in ops:
            sent.append((clock.t, op))
            res = outcome(op) if outcome else (True, None)
            if res[0]:
                violet_apply(world, op)
            answer(fl, op, *res)
        if not ops and not fl.pm.queue:
            break
    clock.t += 5000
    hello()
    return sent


class Names(unittest.TestCase):
    def test_pattern(self):
        self.assertEqual(pattern_names("A-{n}", 3), ["A-1", "A-2", "A-3"])
        self.assertEqual(pattern_names("A-{n}", 3, start=9, pad=3), ["A-009", "A-010", "A-011"])
        self.assertEqual(pattern_names(" x{n}y{n} ", 2, 5), ["x5y5", "x6y6"])
        self.assertEqual(pattern_names("same", 2), ["same", "same"])
        self.assertEqual(pattern_names("A-{n}", 0), [])
        self.assertEqual(pattern_names("A-{n}", 2, start="x", pad=None), ["A-1", "A-2"])

    def test_name_rules(self):
        self.assertIsNone(name_problem("A-1"))
        self.assertIsNone(name_problem("x" * 100))
        self.assertIsNone(name_problem("한글 이름 1"))
        self.assertEqual(name_problem("x" * 101), "too_long")
        self.assertEqual(name_problem(""), "empty")
        self.assertEqual(name_problem("   "), "empty")
        self.assertEqual(name_problem(" a"), "space")
        self.assertEqual(name_problem("a\nb"), "chars")
        self.assertEqual(name_problem("ab***@mail.com"), "mask")        # would be read as an unnamed profile
        self.assertEqual(name_problem(None), "empty")
        self.assertTrue(is_masked("ab***@mail.com") and not is_masked("A-1"))

    def test_preview_numbers_in_list_order_and_changes_nothing(self):
        fl, clock, world, hello = make()
        r = fl.pm.action({"action": "preview", "ids": [104, 100, 102], "name": {"pattern": "A-{n}", "start": 1, "pad": 2}})
        self.assertEqual([(x["id"], x["set"]["name"]) for x in r["rows"]], [(100, "A-01"), (102, "A-02"), (104, "A-03")])
        self.assertEqual((r["errors"], r["counts"]), ([], {"change": 3, "skip": 0, "same": 0}))
        self.assertEqual((fl.pm.rows, fl.pm.queue, fl.pm.before), ({}, [], {}))

    def test_uniqueness_against_all_profiles_case_insensitive(self):
        profiles = [prof(100), prof(101), prof(102, "a-2"), prof(200, "A-9", game="gms")]
        fl, clock, world, hello = make(profiles)
        codes = lambda r: sorted((e.get("id"), e["code"]) for e in r["errors"])
        r = fl.pm.action({"action": "preview", "ids": [100, 101], "name": {"pattern": "A-{n}"}})
        self.assertEqual(codes(r), [(101, "name_taken")])               # "A-2" vs the existing "a-2"
        r = fl.pm.action({"action": "preview", "ids": [100], "name": {"each": {"100": "a-9"}}})
        self.assertEqual(codes(r), [(100, "name_taken")])               # a profile of another game counts too
        r = fl.pm.action({"action": "preview", "ids": [100, 101], "name": {"each": {"100": "Same", "101": "same"}}})
        self.assertEqual(codes(r), [(101, "dup")])
        r = fl.pm.action({"action": "preview", "ids": [100, 101], "name": {"pattern": "fixed"}})
        self.assertIn("pattern", [e["code"] for e in r["errors"]])
        r = fl.pm.action({"action": "preview", "ids": [102], "name": {"each": {"102": "A-2"}}})
        self.assertEqual(r["errors"], [])                               # its own name in another case is fine
        r = fl.pm.action({"action": "preview", "ids": [100, 101], "name": {"each": {"100": "old101", "101": "old100"}}})
        self.assertEqual(codes(r), [(100, "name_taken"), (101, "name_taken")])     # no swaps: a name in use is never asked for
        self.assertEqual(fl.pm.action({"action": "apply", "ids": [100, 101], "name": {"pattern": "A-{n}"}})["error"], "invalid")
        self.assertEqual(fl.pm.queue, [])                               # one bad name blocks the whole batch

    def test_only_classic_profiles_are_listed_and_changed(self):
        fl, clock, world, hello = make([prof(100), prof(200, "g", game="gms")])
        v = fl.public_state("profiles")["pm"]
        self.assertEqual([r["id"] for r in v["rows"]], [100])
        self.assertEqual(v["tower"]["other"], 1)
        r = fl.pm.action({"action": "preview", "ids": [200], "name": {"pattern": "X"}})
        self.assertEqual([e["code"] for e in r["errors"]], ["none"])

    def test_cut_list_blocks_renames(self):
        fl, clock, world, hello = make()
        hello(profilesCut=True)
        r = fl.pm.action({"action": "preview", "ids": [100], "name": {"pattern": "X"}})
        self.assertEqual([e["code"] for e in r["errors"]], ["cut"])
        self.assertEqual(fl.pm.action({"action": "preview", "ids": [100], "settings": {"id": 7}})["errors"], [])


class Proxies(unittest.TestCase):
    def test_one_proxy_for_all_and_the_load_warning(self):
        fl, clock, world, hello = make()
        r = fl.pm.action({"action": "preview", "ids": [100, 101, 102, 103], "proxy": {"mode": "one", "id": 1}})
        self.assertEqual({x["set"]["proxyId"] for x in r["rows"]}, {1})
        self.assertEqual(r["heavy"], [{"proxy": "1.1.1.1:1080", "n": 4}])
        r = fl.pm.action({"action": "preview", "ids": [100, 101, 102], "proxy": {"mode": "one", "id": 1}})
        self.assertEqual(r["heavy"], [])

    def test_every_three_profiles_share_the_next_proxy(self):
        fl, clock, world, hello = make(n=7)
        r = fl.pm.action({"action": "preview", "ids": list(range(100, 107)), "proxy": {"mode": "share", "ids": [2, 1, 3], "per": 3}})
        self.assertEqual([x["set"]["proxyId"] for x in r["rows"]], [2, 2, 2, 1, 1, 1, 3])
        r = fl.pm.action({"action": "preview", "ids": list(range(100, 107)), "proxy": {"mode": "share", "ids": [1, 2], "per": 3}})
        self.assertEqual([e["code"] for e in r["errors"]], ["proxy_short"])

    def test_managed_blocked_and_unknown_proxies_are_refused(self):
        fl, clock, world, hello = make()
        code = lambda body: [e["code"] for e in fl.pm.action({"action": "preview", "ids": [100], **body})["errors"]]
        self.assertEqual(code({"proxy": {"mode": "one", "id": 9}}), ["managed_proxy"])
        self.assertEqual(code({"proxy": {"mode": "one", "id": 77}}), ["not_found"])
        self.assertEqual(code({"proxy": {"mode": "share", "ids": [1, 9]}}), ["managed_proxy"])
        fl.f["proxyQ"]["2.2.2.2:1080"] = {"t": clock.t, "until": clock.t + 1000, "by": "x", "group": None}
        self.assertEqual(code({"proxy": {"mode": "one", "id": 2}}), ["proxy_blocked"])
        self.assertEqual(code({"settings": {"id": 55}}), ["not_found"])
        v = fl.public_state("profiles")["pm"]
        self.assertEqual([(x["id"], x.get("managed"), x.get("blocked")) for x in v["proxies"]], [(1, None, None), (2, None, "quarantine"), (3, None, None), (9, True, None)])

    def test_group_member_keeps_its_group_proxy(self):
        fl, clock, world, hello = make()
        fl.import_roster({"accounts": [{"id": f"old{100 + i}"} for i in range(3)]})
        fl.set_proxy_pool({"proxies": ["1.1.1.1:1080"], "mode": "add"})
        self.assertTrue(fl.group_action({"action": "create", "b1": 1})["ok"])
        hello()
        r = fl.pm.action({"action": "apply", "ids": [100, 103], "proxy": {"mode": "one", "id": 2}})
        rows = {x["id"]: x for x in r["rows"]}
        self.assertEqual((rows[100]["skip"], rows[103].get("skip")), ("group_proxy", None))
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[100]["err"], fl.pm.queue), ("skipped", "group_proxy", [103]))
        r = fl.pm.action({"action": "preview", "ids": [100], "proxy": {"mode": "one", "id": 1}})      # the group's own proxy is fine
        self.assertEqual((r["rows"][0].get("skip"), r["rows"][0]["set"]), (None, {"proxyId": 1}))


class Ops(unittest.TestCase):
    def test_only_changed_fields_go_out(self):
        profiles = [prof(100, "A-1", proxyId=1, settingsId=7), prof(101, proxyId=1)]
        fl, clock, world, hello = make(profiles)
        r = fl.pm.action({"action": "apply", "ids": [100, 101], "name": {"pattern": "A-{n}"}, "proxy": {"mode": "one", "id": 1}, "settings": {"id": 7}})
        self.assertEqual((r["queued"], r["same"]), (1, 1))
        ops = beat(fl, clock)
        self.assertEqual(ops, [{"op": "update", "id": 1, "profile": 101, "expect": "old101", "name": "A-2", "settingsId": 7}])

    def test_burst_of_five_then_one_per_gap(self):
        fl, clock, world, hello = make(n=30)
        fl.pm.action({"action": "apply", "ids": list(range(100, 130)), "name": {"pattern": "N-{n}"}})
        t0 = clock.t
        sent = run(fl, clock, world, hello, steps=200)
        times = [t - t0 for t, _ in sent]
        self.assertEqual(len(sent), 30)
        self.assertEqual(sum(1 for t in times if t == times[0]), 5)                      # the first answer carries 5 ...
        for i in range(len(times)):                                                     # ... and never more than 5 + 1 per 1.1 s after that
            self.assertLessEqual(i + 1, 5 + (times[i] - times[0]) // profmgr.OP_GAP_MS + 1, (i, times[i]))
        self.assertEqual(max(sum(1 for t in times if t == x) for x in set(times[5:])), 1)
        self.assertEqual({r["st"] for r in fl.pm.rows.values()}, {"done"})
        self.assertEqual(sorted(p["name"] for p in fl.f["profiles"])[:2], ["N-1", "N-10"])

    def test_a_controller_without_the_update_op_gets_none(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "X"}})
        clock.t += 5000
        self.assertEqual(fl.report({"pc": 1, "event": "heartbeat"})["ops"], [])
        self.assertEqual(hello(ctl=None)["ops"], [])
        self.assertEqual(len(beat(fl, clock)), 1)

    def test_a_list_from_an_old_controller_changes_no_row(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100, 101], "name": {"pattern": "O-{n}"}})
        op = beat(fl, clock)[0]
        violet_apply(world, op); answer(fl, op)
        clock.t += 5000
        fl.hello({"pc": 2, "current": 1, "profiles": [{"id": p["id"], "name": p["name"], "running": False} for p in world["profiles"]], "proxies": PROXIES})
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[101]["st"]), ("verify", "sent"))       # no game / settings ids in it: proves nothing
        self.assertEqual(beat(fl, clock), [])
        self.assertEqual(fl.pm.action({"action": "undo"}), {"error": "no_list"})
        self.assertEqual(fl.pm.action({"action": "retry"}), {"error": "no_list"})
        hello()
        self.assertEqual(fl.pm.rows[100]["st"], "done")

    def test_nothing_goes_out_while_halted(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "X"}})
        fl.halt_set({"action": "halt"})
        self.assertEqual(beat(fl, clock), [])
        fl.halt_set({"action": "resume"})
        self.assertEqual(len(beat(fl, clock)), 1)

    def test_running_profiles_are_skipped_and_can_be_retried_later(self):
        profiles = [prof(100, running=True), prof(101), prof(102)]
        fl, clock, world, hello = make(profiles)
        r = fl.pm.action({"action": "apply", "ids": [100, 101, 102], "name": {"pattern": "R-{n}"}})
        self.assertEqual((r["queued"], r["skipped"]), (2, 1))
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[100]["err"]), ("skipped", "running"))
        world["profiles"][2]["running"] = True                           # 102 starts between the preview and its turn
        hello(ctl=None)                                                  # (a list from a controller that takes no ops)
        sent = run(fl, clock, world, hello)
        self.assertEqual([op["profile"] for _, op in sent], [101])
        self.assertEqual({pid: r["st"] for pid, r in fl.pm.rows.items()}, {100: "skipped", 101: "done", 102: "skipped"})
        self.assertEqual(fl.pm.action({"action": "retry"}), {"ok": True, "queued": 0, "skipped": 2})      # still running
        for p in world["profiles"]:
            p["running"] = False
        hello()
        self.assertEqual(fl.pm.action({"action": "retry"}), {"ok": True, "queued": 2, "skipped": 0})
        sent = run(fl, clock, world, hello)
        self.assertEqual(sorted((op["profile"], op["name"]) for _, op in sent), [(100, "R-1"), (102, "R-3")])     # the planned names are kept
        self.assertEqual({r["st"] for r in fl.pm.rows.values()}, {"done"})

    def test_controller_says_running(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "X"}})
        run(fl, clock, world, hello, outcome=lambda op: (False, "running"))
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[100]["err"]), ("skipped", "running"))

    def test_roster_account_seen_running_by_site_or_controller_is_skipped(self):
        fl, clock, world, hello = make()
        fl.import_roster({"accounts": [{"id": "old100"}]})
        hello()
        fl.web_sync({"computers": [], "profiles": [{"name": "old100", "pcBadge": "Active on 1"}], "complete": True})
        r = fl.pm.action({"action": "preview", "ids": [100], "name": {"pattern": "X"}})
        self.assertEqual(r["rows"][0]["skip"], "running")


class Verify(unittest.TestCase):
    def test_done_only_when_the_next_list_shows_it(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "X"}, "proxy": {"mode": "one", "id": 2}, "settings": {"id": 8}})
        op = beat(fl, clock)[0]
        answer(fl, op)
        self.assertEqual(fl.pm.rows[100]["st"], "verify")                # Violet said ok: not "done" yet
        violet_apply(world, op)
        clock.t += 1000
        hello()
        self.assertEqual(fl.pm.rows[100]["st"], "done")
        v = fl.public_state("profiles")["pm"]
        self.assertEqual((v["rows"][0]["name"], v["rows"][0]["proxy"], v["rows"][0]["settings"]), ("X", "2.2.2.2:1080", "Hero"))
        self.assertEqual(v["job"]["100"]["st"], "done")

    def test_ok_but_not_in_the_list_is_a_failure(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "X"}})
        answer(fl, beat(fl, clock)[0])
        clock.t += 1000
        hello()
        self.assertEqual(fl.pm.rows[100]["st"], "verify")                # a list this fresh proves nothing yet
        clock.t += 5000
        hello()
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[100]["err"]), ("failed", "not_applied"))

    def test_violet_error_codes_are_kept_per_row(self):
        for code in ("not_found", "managed_proxy", "invalid", "name_mismatch"):
            fl, clock, world, hello = make()
            fl.pm.action({"action": "apply", "ids": [100], "proxy": {"mode": "one", "id": 1}})
            run(fl, clock, world, hello, outcome=lambda op: (False, code))
            self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[100]["err"]), ("failed", code))
            self.assertEqual(fl.public_state("profiles")["pm"]["job"]["100"]["err"], code)

    def test_timeout_is_never_sent_again_before_the_list_was_checked(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100, 101], "name": {"pattern": "T-{n}"}})
        ops = beat(fl, clock)
        violet_apply(world, ops[0])                                       # the first one went through although Violet timed out
        answer(fl, ops[0], False, "timeout"); answer(fl, ops[1], False, "timeout")
        self.assertEqual({r["st"] for r in fl.pm.rows.values()}, {"verify"})
        for _ in range(30):
            self.assertEqual(beat(fl, clock), [])                         # nothing is repeated on its own
        hello()
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[101]["st"], fl.pm.rows[101]["err"]), ("done", "failed", "timeout"))
        self.assertEqual(fl.pm.action({"action": "retry"})["queued"], 1)  # the admin's retry, after the list was looked at
        self.assertEqual([o["profile"] for o in beat(fl, clock)], [101])

    def test_no_answer_at_all_becomes_timeout_and_waits_for_the_list(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "X"}})
        self.assertEqual(len(beat(fl, clock)), 1)
        for _ in range(100):
            self.assertEqual(beat(fl, clock), [])
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[100]["err"]), ("verify", "timeout"))
        clock.t += 5000
        hello()
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[100]["err"]), ("failed", "timeout"))

    def test_rate_limited_backs_off_and_gives_up_after_three(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "X"}})
        op = beat(fl, clock)[0]
        answer(fl, op, False, "rate_limited")
        self.assertEqual(fl.pm.rows[100]["st"], "queued")
        self.assertEqual(beat(fl, clock), [])                             # held back for a few seconds
        clock.t += profmgr.BUSY_HOLD_MS
        op2 = beat(fl, clock)[0]
        self.assertNotEqual(op2["id"], op["id"])
        answer(fl, op, True)                                              # a late answer to the old request is ignored
        self.assertEqual(fl.pm.rows[100]["st"], "sent")
        answer(fl, op2, False, "rate_limited")
        clock.t += profmgr.BUSY_HOLD_MS
        answer(fl, beat(fl, clock)[0], False, "rate_limited")
        self.assertEqual((fl.pm.rows[100]["st"], fl.pm.rows[100]["err"]), ("failed", "rate_limited"))

    def test_profile_gone_and_name_taken_meanwhile(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100, 101], "name": {"pattern": "G-{n}"}})
        world["profiles"] = [p for p in world["profiles"] if p["id"] != 100]
        world["profiles"][1]["name"] = "g-2"                              # somebody else took 101's new name in the Violet menu
        hello(ctl=None)
        self.assertEqual(beat(fl, clock), [])
        self.assertEqual((fl.pm.rows[100]["err"], fl.pm.rows[101]["err"]), ("gone", "name_taken"))


class Links(unittest.TestCase):
    def setup(self):
        fl, clock, world, hello = make([prof(100, "1-1-A"), prof(101, "user1@mail.com"), prof(102, "us***@mail.com"), prof(103)])
        fl.import_roster({"accounts": [{"id": f"user{i}@mail.com"} for i in range(3)]})
        fl.f["roster"]["user0@mail.com"].update(profName="1-1-A", provName="1-1-A")
        for e in fl.f["roster"].values():
            e["profileId"] = None
        hello()
        self.assertEqual([fl.f["roster"][f"user{i}@mail.com"]["profileId"] for i in range(3)], [100, 101, 102])      # by our name, by login, by mask
        return fl, clock, world, hello

    def test_rename_of_a_linked_profile_moves_the_link(self):
        fl, clock, world, hello = self.setup()
        r = fl.pm.action({"action": "apply", "ids": [100, 101], "name": {"each": {"100": "Main-1", "101": "Main-2"}}})
        self.assertEqual([x["warn"] for x in r["rows"]], [["relink"], ["relink"]])
        run(fl, clock, world, hello)
        e0, e1 = fl.f["roster"]["user0@mail.com"], fl.f["roster"]["user1@mail.com"]
        self.assertEqual((e0["profileId"], e0["profName"], e0["provName"], e0["match"]), (100, "Main-1", "Main-1", "ok"))
        self.assertEqual((e1["profileId"], e1["profName"], e1["match"]), (101, "Main-2", "ok"))
        self.assertEqual(fl._card_name("user1@mail.com"), "Main-2")       # what the browser agent presses Launch on
        hits, _ = fl._web_resolve([{"name": "Main-1"}, {"name": "Main-2"}], True)
        self.assertEqual({l: h["run"] for l, h in hits.items()}, {"user0@mail.com": "Main-1", "user1@mail.com": "Main-2"})
        self.assertEqual(fl._prov_name({"bundle": 1, "n": 1, "accounts": ["user0@mail.com"], "id": 1}, "user0@mail.com"), "Main-1")

    def test_names_that_would_tie_a_profile_to_another_account_are_refused(self):
        fl, clock, world, hello = self.setup()
        code = lambda pid, name: [e["code"] for e in fl.pm.action({"action": "preview", "ids": [pid], "name": {"each": {str(pid): name}}})["errors"]]
        self.assertEqual(code(103, "user2@mail.com"), ["roster_login"])   # would be read as that account's profile
        self.assertEqual(code(103, "USER2@mail.com"), ["roster_login"])
        self.assertEqual(code(103, "4-2_user2@mail.com"), ["roster_login"])      # the old "<bundle>-<n>_<login>" shape
        self.assertEqual(code(103, "us***@mail.com"), ["mask"])
        fl.f["roster"]["user2@mail.com"]["provName"] = "1-1-C"            # a creation that is on its way under this name
        self.assertEqual(code(103, "1-1-c"), ["roster_name"])
        self.assertEqual(code(100, "user0@mail.com"), [])                 # its own account's id is fine

    def test_profile_waiting_for_deletion_is_left_alone(self):
        fl, clock, world, hello = self.setup()
        fl.f["delQ"]["user0@mail.com"] = {"t": clock.t, "name": "1-1-A", "tries": 0}
        r = fl.pm.action({"action": "preview", "ids": [100], "name": {"pattern": "X"}})
        self.assertEqual(r["rows"][0]["skip"], "delete_pending")

    def test_proxy_of_an_ungrouped_linked_account_follows(self):
        fl, clock, world, hello = self.setup()
        fl.set_proxy_pool({"proxies": ["2.2.2.2:1080"], "mode": "add"})
        fl.pm.action({"action": "apply", "ids": [101], "proxy": {"mode": "one", "id": 2}})
        run(fl, clock, world, hello)
        self.assertEqual(fl.f["roster"]["user1@mail.com"]["proxy"], "2.2.2.2:1080")


class Undo(unittest.TestCase):
    def test_undo_puts_back_name_proxy_and_settings(self):
        profiles = [prof(100, "keep", proxyId=1, settingsId=7), prof(101, "ab***@mail.com"), prof(102)]
        fl, clock, world, hello = make(profiles)
        fl.pm.action({"action": "apply", "ids": [100, 101], "name": {"pattern": "U-{n}"}, "proxy": {"mode": "one", "id": 2}, "settings": {"id": 8}})
        run(fl, clock, world, hello)
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "second"}})       # a second change: undo still goes back to the start
        run(fl, clock, world, hello)
        self.assertEqual([(p["name"], p["proxyId"], p["settingsId"]) for p in world["profiles"][:2]], [("second", 2, 8), ("U-2", 2, 8)])
        self.assertEqual(fl.public_state("profiles")["pm"]["undo"], 2)
        self.assertEqual(fl.pm.action({"action": "undo"}), {"ok": True, "queued": 2, "skipped": 0, "failed": 0})
        sent = run(fl, clock, world, hello)
        ops = {op["profile"]: op for _, op in sent}
        self.assertEqual({k: ops[100][k] for k in ("name", "proxyId", "settingsId")}, {"name": "keep", "proxyId": 1, "settingsId": 7})
        self.assertEqual({k: ops[101][k] for k in ("name", "after", "proxyId", "settingsId")}, {"name": "", "after": "ab***@mail.com", "proxyId": 0, "settingsId": 0})
        self.assertEqual([(p["name"], p["proxyId"], p["settingsId"]) for p in world["profiles"][:2]], [("keep", 1, 7), ("ab***@mail.com", None, None)])
        self.assertEqual({r["st"] for r in fl.pm.rows.values()}, {"done"})
        self.assertEqual(fl.pm.before, {})
        self.assertEqual(fl.pm.action({"action": "undo"}), {"ok": True, "queued": 0, "skipped": 0, "failed": 0})

    def test_undo_of_a_running_profile_waits_for_retry_and_a_taken_old_name_fails(self):
        fl, clock, world, hello = make()
        fl.pm.action({"action": "apply", "ids": [100, 101], "name": {"pattern": "U-{n}"}})
        run(fl, clock, world, hello)
        world["profiles"][0]["running"] = True
        world["profiles"][2]["name"] = "old101"                           # somebody reused 101's old name meanwhile
        hello()
        self.assertEqual(fl.pm.action({"action": "undo"}), {"ok": True, "queued": 0, "skipped": 1, "failed": 1})
        self.assertEqual((fl.pm.rows[100]["err"], fl.pm.rows[101]["err"]), ("running", "name_taken"))
        world["profiles"][0]["running"] = False
        hello()
        self.assertEqual(fl.pm.action({"action": "retry", "ids": [100]})["queued"], 1)
        run(fl, clock, world, hello)
        self.assertEqual(world["profiles"][0]["name"], "old100")

    def test_cancel_and_clear(self):
        fl, clock, world, hello = make(n=12)
        fl.pm.action({"action": "apply", "ids": list(range(100, 112)), "name": {"pattern": "C-{n}"}})
        self.assertEqual(len(beat(fl, clock)), 5)
        self.assertEqual(fl.pm.action({"action": "cancel"}), {"ok": True, "cancelled": 7})
        self.assertEqual(fl.pm.action({"action": "clear"}), {"ok": True, "cleared": 0})      # what is on its way stays visible
        self.assertEqual(len(fl.pm.rows), 5)


class Secrets(unittest.TestCase):
    def test_no_secret_reaches_ops_views_or_saved_state(self):
        fl, clock, world, hello = make()
        fl.hello({"pc": 1, "current": 1, "ctl": 2, "profiles": world["profiles"], "settingsList": SETTINGS,
                  "proxies": [{"id": 1, "name": "a", "ip": "1.1.1.1", "port": 1080, "username": "PXUSER", "password": "PXPASS", "auth": True}]})
        fl.pm.action({"action": "apply", "ids": [100], "name": {"pattern": "X"}, "proxy": {"mode": "one", "id": 1}})
        ops = beat(fl, clock)
        self.assertEqual(set(ops[0]), {"op", "id", "profile", "expect", "name", "proxyId"})
        blob = json.dumps([ops, fl.public_state("profiles"), fl.farm.s])
        self.assertNotIn("PXUSER", blob)
        self.assertNotIn("PXPASS", blob)
        self.assertNotIn("email", json.dumps(fl.public_state("profiles")))
        self.assertNotIn("_pm", fl.farm.s.get("fleet", {}))               # the job is never written to the state file


if __name__ == "__main__":
    unittest.main()
