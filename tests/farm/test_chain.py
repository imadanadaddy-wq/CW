"""Ban chain (proxy quarantine, held groups, attention view, profile deletion queue), Discord webhook, daily hours, state migration.
Run: python3 tests/farm/test_chain.py"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from farm import FarmStore
import fleet
from fleet import Fleet, HOUR, DAY, QUARANTINE_MS
from notify import Notifier, HOOK_RE
from secrets_store import SecretStore

HOOK = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 60       # shaped like one; not a real webhook


class Clock:
    def __init__(self, t=1_700_000_000_000):
        self.t = t
    def __call__(self):
        return self.t



class LoginRefused(unittest.TestCase):
    """"Having trouble logging in?" at character select: counted per proxy, not against the account; 3 in 30 min stop the group."""
    def test_three_refusals_on_one_proxy_hold_its_group_and_no_account_fails(self):
        farm, fl, clock = make()
        tower(fl)
        g = sorted(fl.f["groups"], key=lambda g: (g["bundle"], g["n"]))[0]
        pids = [str(fl.f["roster"][x]["profileId"]) for x in g["accounts"]]
        for i, pid in enumerate([pids[0], pids[1], pids[0]]):
            fl.report({"pc": 1, "account": int(pid), "event": "error", "code": "login_refused", "msg": "refused", "stage": "LOGIN"})
            clock.t += 60_000
            if i < 2:
                self.assertIsNone(g.get("hold"))
        self.assertEqual(g["hold"]["why"], "refused")
        self.assertEqual(fl._group_state(g), "hold")
        self.assertTrue(all((farm.s["accounts"].get(p) or {}).get("fails", 0) == 0 for p in pids))      # not the accounts' fault
        self.assertTrue(any("입장이 3번 거부" in x for x in fl.hook.out))
        other = [x for x in fl.f["groups"] if x is not g][0]
        self.assertIsNone(other.get("hold"))                                           # another proxy: untouched

class Said:
    """Stands in for notify.Notifier: keeps what would go to Discord."""
    def __init__(self):
        self.out = []
    def send(self, text):
        self.out.append(text); return True
    def status(self):
        return {"set": True, "source": "store", "okAt": None, "err": None, "canStore": True}


def make(accounts=9, proxies=4, groups=2, sessions=3, path=None, clock=None, seed=None):
    clock = clock or Clock()
    farm = FarmStore(path, clock=clock)
    if seed:
        farm.s["fleet"] = {"seed": seed}           # a fixed shift plan (block times), so a test can rely on where the blocks lie
    store = SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok")
    fl = Fleet(farm, store)
    fl.hook = Said()
    fl.set_pc({"pc": 1, "sessions": sessions})
    fl.secrets_import({"accounts": [{"id": f"acc{i}@mail.com", "pw": f"PW{i}"} for i in range(accounts)],
                       "proxies": [{"ip": f"10.0.0.{i}", "port": "80", "user": f"pu{i}", "pw": f"PXPW{i}"} for i in range(proxies)]})
    assert fl.group_action({"action": "create", "b1": groups})["ok"]
    for g in fl.f["groups"]:
        for i, login in enumerate(g["accounts"]):
            fl.f["roster"][login]["profName"] = f"{fl._gname(g)}-{'ABC'[i]}"
    return farm, fl, clock


def web(fl, cards, complete=True):
    return fl.web_sync({"computers": [{"name": "1", "online": True}], "profiles": cards, "complete": complete})


def cards_of(fl, banned=None):
    """One card per roster account, named like its profile; banned = {login: ban text}."""
    banned = banned or {}
    return [{"name": e["profName"], "banned": l in banned, "ban": banned.get(l, "")} for l, e in fl.f["roster"].items() if e.get("profName")]


def tower(fl, running=()):
    profs = [{"id": 500 + i, "name": e["profName"], "running": l in running} for i, (l, e) in enumerate(fl.f["roster"].items()) if e.get("profName")]
    return fl.hello({"pc": 1, "profiles": profs, "proxies": [], "classes": ["Hero"], "stage": "LOGIN"})


class Chain(unittest.TestCase):
    def test_a_ban_quarantines_the_proxy_and_holds_the_whole_group(self):
        farm, fl, clock = make()
        g, other = fl.f["groups"]
        victim, px = g["accounts"][0], g["proxy"]
        r = web(fl, cards_of(fl, {victim: "Reported suspension Temp ban Reported: now"}))
        self.assertEqual(r["marked"], 1)
        self.assertEqual(fl._group_state(g), "hold")
        self.assertEqual(fl._group_state(other), "ok")                              # only the groups of that proxy
        self.assertIsNone(next((s for s in fl.f["slots"].values() if s.get("group") == g["id"]), None))      # no seat: nothing of it runs
        self.assertIsNotNone(next((s for s in fl.f["slots"].values() if s.get("group") == other["id"]), None))
        self.assertTrue(fl._quarantined(px))
        self.assertEqual(fl.f["proxyQ"][px]["until"] - clock.t, 7 * DAY)
        self.assertNotIn(px, fl._free_proxies())
        self.assertEqual(fl.f["delQ"], {})                                          # a timed ban is reported, never deleted
        text = "\n".join(fl.hook.out)
        self.assertIn("기간", text); self.assertIn("7일 격리", text); self.assertIn("밴 아님(주의)", text)
        self.assertNotIn(victim, text)                                              # masked login only
        self.assertNotIn("PW0", text); self.assertNotIn("PXPW", text)
        self.assertIsNone(fl.f["undo"])

    def test_a_client_of_a_held_group_is_closed_and_nothing_of_it_is_launched(self):
        farm, fl, clock = make()
        tower(fl)
        g = fl.f["groups"][0]
        mate = g["accounts"][1]
        pid = fl.f["roster"][mate]["profileId"]
        self.assertIsNotNone(pid)
        fl.hello({"pc": 1, "current": pid, "classes": ["Hero"], "stage": "LOGIN"})
        web(fl, cards_of(fl, {g["accounts"][0]: "Temp ban"}))
        cmd = fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD"})["cmd"]
        self.assertEqual((cmd["action"], cmd["mode"]), ("finish", "terminate"))
        for _ in range(60 * 24):                                                    # a whole day: never launched
            clock.t += 60_000
            fl.f["pcs"]["1"]["web"] = clock.t
            self.assertFalse([x for x in fl.web_launch() if x["login"] in g["accounts"]])
        r = fl.force_set({"logins": [mate]})
        self.assertEqual((r["queued"], r["skipped"]), (0, [mate]))                 # "launch now" does not get around the hold either

    def test_other_accounts_of_the_group_perma_is_queued_temp_is_only_reported(self):
        farm, fl, clock = make()
        g = fl.f["groups"][0]
        a, b, c = g["accounts"]
        web(fl, cards_of(fl, {a: "Perma ban", b: "Temp ban until 12/20"}))
        self.assertEqual(set(fl.f["delQ"]), {a})
        text = "\n".join(fl.hook.out)
        self.assertIn("영구", text); self.assertIn("기간 밴: 삭제하지 않고 보고만", text)
        att = fl.public_state("attention")["attention"]
        self.assertEqual([x["name"] for x in att["groups"]], [fl._gname(g)])
        kinds = {x["login"]: x.get("banKind") for x in att["groups"][0]["accounts"]}
        self.assertEqual(kinds, {a: "perma", b: "temp", c: None})
        self.assertEqual([x["login"] for x in att["deletes"]], [a])
        self.assertEqual(att["quarantine"][0]["proxy"], g["proxy"])
        self.assertEqual(fl.public_state("main")["alerts"]["hold"], 1)
        self.assertEqual(fl.public_state("main")["counts"]["attention"], 1)

    def test_ban_kind_of_the_notices_the_site_really_showed(self):
        real_en = "Reported suspension ended 2026-12-04 09:28:00 UTC (not rechecked) · Game account blocked (reason 2) (2) This account has been blocked for being involved in botting activities. Reported: 2026-12-03 21:27:52 UTC"
        real_ko = "보고된 정지 종료: 2026-12-04 09:28:00 UTC (재확인 안 됨) · Game account blocked (reason 2) (2) 보고 시각: 2026-12-03 21:27:52 UTC"
        self.assertEqual([fleet.ban_kind(x) for x in (real_en, real_ko, "Temp ban", "Perma ban", "Temp ban, then Perma ban", "Game account blocked", "", None)],
                         ["temp", "temp", "temp", "perma", "perma", "unknown", "unknown", "unknown"])
        farm, fl, clock = make()
        a = fl.f["groups"][0]["accounts"][0]
        web(fl, cards_of(fl, {a: real_en}))
        self.assertEqual((fl.f["roster"][a]["banKind"], fl.f["delQ"]), ("temp", {}))  # never a deletion without the word "perma"
        web(fl, cards_of(fl, {fl.f["groups"][1]["accounts"][0]: "Game account blocked", a: real_en}))
        self.assertEqual(fl.f["delQ"], {})

    def test_a_timed_ban_that_turns_perma_later_is_queued_then(self):
        farm, fl, clock = make()
        a = fl.f["groups"][0]["accounts"][0]
        web(fl, cards_of(fl, {a: "Temp ban"}))
        self.assertEqual(fl.f["delQ"], {})
        web(fl, cards_of(fl, {a: "Perma ban"}))
        self.assertEqual(set(fl.f["delQ"]), {a})
        web(fl, cards_of(fl, {a: "Perma ban"}))                                      # the same notice again: nothing new is said
        self.assertEqual(len(fl.hook.out), 2)

    def test_delete_op_needs_a_perma_ban_the_admin_or_the_switch_and_exactly_one_profile(self):
        farm, fl, clock = make()
        tower(fl)
        g = fl.f["groups"][0]
        a = g["accounts"][0]
        web(fl, cards_of(fl, {a: "Perma ban"}))
        clock.t += fleet.PROV_GAP_MAX_MS
        self.assertEqual(fl._ops(1), [])                                            # auto delete is off by default
        self.assertTrue(fl.chain_action({"action": "auto_delete", "on": True})["autoDelete"])
        tower(fl, running=[a])
        self.assertEqual(fl._ops(1), [])                                            # never while its game runs
        op = tower(fl)["ops"][0]                                                    # the game is closed: the tower gets the request
        self.assertEqual((op["op"], op["login"], op["name"]), ("delete", a, fl.f["roster"][a]["profName"]))
        self.assertEqual(op["profile"], fl.f["roster"][a]["profileId"])
        self.assertNotIn("password", op)
        self.assertEqual(fl._ops(1), [])                                            # one request, then wait for its answer
        fl.report({"pc": 1, "event": "op_result", "op": "delete", "login": a, "ok": False, "error": "failed"})
        self.assertIn("failed", fl.public_state("attention")["attention"]["deletes"][0]["err"])
        clock.t += fleet.LAUNCH_RETRY_MS + fleet.PROV_GAP_MAX_MS
        self.assertEqual(fl._ops(1)[0]["op"], "delete")
        fl.report({"pc": 1, "event": "op_result", "op": "delete", "login": a, "ok": True})
        self.assertNotIn(a, fl.f["roster"]); self.assertNotIn(a, g["accounts"]); self.assertEqual(fl.f["delQ"], {})
        self.assertIsNone(fl.sec.account_credentials(a))
        self.assertEqual(fl._group_state(g), "hold")                                # still the admin's to release
        self.assertIn("삭제 완료", fl.hook.out[-1])

    def test_delete_is_dropped_when_the_ban_is_gone_or_the_name_is_not_unique(self):
        farm, fl, clock = make()
        tower(fl)
        a, b = fl.f["groups"][0]["accounts"][:2]
        web(fl, cards_of(fl, {a: "Perma ban", b: "Perma ban"}))
        fl.chain_action({"action": "auto_delete", "on": True})
        fl.f["profiles"].append({"id": 999, "name": fl.f["roster"][a]["profName"], "running": False, "proxyId": None})   # two profiles of that name
        clock.t += fleet.PROV_GAP_MAX_MS
        op = fl._ops(1)[0]
        self.assertEqual(op["login"], b)                                            # a is skipped (not unique), b goes
        self.assertTrue(fl.f["delQ"][a]["err"])
        web(fl, cards_of(fl, {b: "Perma ban"}))                                      # a's notice is gone on a complete read
        clock.t += fleet.LAUNCH_RETRY_MS + fleet.PROV_GAP_MAX_MS
        fl._ops(1)
        self.assertNotIn(a, fl.f["delQ"])
        self.assertIn(a, fl.f["roster"])

    def test_manual_delete_now_and_cancel(self):
        farm, fl, clock = make()
        tower(fl)
        a = fl.f["groups"][0]["accounts"][0]
        web(fl, cards_of(fl, {a: "Perma ban"}))
        self.assertIn("error", fl.chain_action({"action": "delete_now", "login": "nobody"}))
        self.assertTrue(fl.chain_action({"action": "delete_now", "login": a})["ok"])
        clock.t += fleet.PROV_GAP_MAX_MS
        self.assertEqual(fl._ops(1)[0]["op"], "delete")
        self.assertTrue(fl.chain_action({"action": "delete_cancel", "login": a})["ok"])
        fl.report({"pc": 1, "event": "op_result", "op": "delete", "login": a, "ok": True})    # a late answer for a cancelled request
        self.assertIn(a, fl.f["roster"])

    def test_groups_that_used_the_proxy_before_are_held_too(self):
        farm, fl, clock = make(proxies=4)
        g1, g2 = fl.f["groups"]
        old = g1["proxy"]
        self.assertTrue(fl.group_action({"action": "replace_proxy", "id": g1["id"]})["ok"])   # g1 moves to a spare proxy
        clock.t += HOUR
        self.assertTrue(fl.group_action({"action": "replace_proxy", "id": g2["id"], "proxy": old})["ok"])   # g2 takes g1's old one
        web(fl, cards_of(fl, {g2["accounts"][0]: "Temp ban"}))
        self.assertEqual((fl._group_state(g2), fl._group_state(g1)), ("hold", "hold"))
        self.assertTrue(fl._quarantined(old)); self.assertFalse(fl._quarantined(g1["proxy"]))

    def test_quarantine_lasts_seven_days_unless_the_admin_lifts_it_or_replaces_the_proxy(self):
        farm, fl, clock = make()
        g = fl.f["groups"][0]
        px = g["proxy"]
        web(fl, cards_of(fl, {g["accounts"][0]: "Temp ban"}))
        fl.chain_action({"action": "unhold", "id": g["id"]})
        self.assertEqual(fl._group_state(g), "ban")
        web(fl, cards_of(fl))                                                        # the timed ban is over: the notice is gone
        self.assertEqual(fl._group_state(g), "proxy")                               # ... the proxy still sits out its 7 days
        self.assertIn("error", fl.group_action({"action": "replace_proxy", "id": fl.f["groups"][1]["id"], "proxy": px}))
        clock.t += QUARANTINE_MS - 1000
        self.assertEqual(fl._group_state(g), "proxy")
        clock.t += 2000
        web(fl, cards_of(fl))
        self.assertEqual(fl._group_state(g), "ok")
        self.assertEqual(fl.f["proxyQ"], {})
        self.assertIsNotNone(next((s for s in fl.f["slots"].values() if s.get("group") == g["id"]), None))
        # the admin's two ways out before that
        farm, fl, clock = make()
        g = fl.f["groups"][0]
        px = g["proxy"]
        web(fl, cards_of(fl, {g["accounts"][0]: "Temp ban"}))
        web(fl, cards_of(fl))
        fl.chain_action({"action": "unhold", "id": g["id"]})
        self.assertTrue(fl.group_action({"action": "replace_proxy", "id": g["id"]})["ok"])
        self.assertEqual(fl._group_state(g), "ok")
        self.assertTrue(fl._quarantined(px))                                        # the old proxy itself stays out
        self.assertTrue(fl.chain_action({"action": "release_proxy", "proxy": px})["ok"])
        self.assertIn(px, fl._free_proxies())

    def test_removing_and_adding_the_proxy_again_does_not_end_its_quarantine(self):
        farm, fl, clock = make()
        g = fl.f["groups"][0]
        px = g["proxy"]
        web(fl, cards_of(fl, {g["accounts"][0]: "Temp ban"}))
        fl.set_proxy_pool({"proxies": [px], "mode": "remove"})
        fl.set_proxy_pool({"proxies": [px], "mode": "add"})
        self.assertNotIn(px, fl._free_proxies())

    def test_auto_refill_leaves_a_held_group_alone(self):
        farm, fl, clock = make()
        fl.group_action({"action": "auto", "on": True})
        g = fl.f["groups"][0]
        before, px = list(g["accounts"]), g["proxy"]
        web(fl, cards_of(fl, {before[0]: "Temp ban"}))
        fl.assign()
        self.assertEqual((g["accounts"], g["proxy"]), (before, px))

    def test_mass_ban_halt_and_chain_together(self):
        farm, fl, clock = make(accounts=18, proxies=6, groups=6, sessions=6)
        web(fl, cards_of(fl))                                                        # baseline: nothing banned
        clock.t += 60_000
        victims = [g["accounts"][0] for g in fl.f["groups"][:5]]
        web(fl, cards_of(fl, {v: "Perma ban" for v in victims}))
        self.assertTrue(fl.f["halt"]["on"])
        self.assertEqual(sum(1 for g in fl.f["groups"] if g.get("hold")), 5)
        self.assertTrue(any("전체 정지" in t for t in fl.hook.out))
        fl.chain_action({"action": "auto_delete", "on": True})
        tower(fl)
        clock.t += fleet.PROV_GAP_MAX_MS
        self.assertEqual(fl._ops(1), [])                                            # nothing is sent to Violet during a halt

    def test_hold_by_hand_export_import_and_state_from_an_older_version(self):
        farm, fl, clock = make()
        g = fl.f["groups"][1]
        self.assertEqual(fl.chain_action({"action": "hold", "id": g["id"]})["state"], "hold")
        lay = fl.export_layout()
        self.assertEqual([x.get("hold") for x in lay["groups"]], [None, True])
        self.assertTrue(fl.import_layout({"layout": json.loads(json.dumps(lay))})["ok"])
        self.assertEqual([fl._group_state(x) for x in fl.f["groups"]], ["ok", "hold"])
        # a state file from before the chain existed, with a ban the site had already shown
        farm2 = FarmStore(None, clock=clock)
        old = json.loads(json.dumps(fl.f))
        for k in ("proxyQ", "chain", "delQ"):
            old.pop(k)
        for x in old["groups"]:
            x.pop("hold", None)
        victim = old["groups"][0]["accounts"][2]
        old["roster"][victim].update(bad=True, badSrc="web", banKind="temp", banText="Temp ban")
        farm2.s["fleet"] = old
        fl2 = Fleet(farm2)
        self.assertEqual([fl2._group_state(x) for x in fl2.f["groups"]], ["hold", "ok"])
        self.assertTrue(fl2._quarantined(fl2.f["groups"][0]["proxy"]))
        self.assertEqual(fl2.public_state("attention")["attention"]["webhook"]["set"], False)
        fl3 = Fleet(farm2)                                                           # a second start does not do it again
        fl3.chain_action({"action": "unhold", "id": fl3.f["groups"][0]["id"]})
        self.assertEqual(Fleet(farm2)._group_state(farm2.s["fleet"]["groups"][0]), "ban")


class Webhook(unittest.TestCase):
    def _notifier(self, env="", answers=None):
        store = SecretStore(os.path.join(tempfile.mkdtemp(), "secrets.enc"), "tok")
        sent, answers = [], list(answers or [])
        def post(url, payload, timeout=10.0):
            sent.append((url, payload))
            return answers.pop(0) if answers else (204, None)
        return Notifier(store, env, post=post), store, sent

    def test_only_discord_webhook_urls_are_accepted(self):
        for bad in ("http://discord.com/api/webhooks/123456/" + "a" * 60, "https://example.com/api/webhooks/123456/" + "a" * 60,
                    "https://discord.com.evil.io/api/webhooks/123456/" + "a" * 60, "https://discord.com/api/webhooks/123456/" + "a" * 60 + "?x=http://169.254.169.254",
                    "https://discord.com/api/webhooks/../../x", "", None, "https://user@discord.com/api/webhooks/123456/" + "a" * 60):
            self.assertIsNone(HOOK_RE.match(str(bad or "")), bad)
        n, store, sent = self._notifier()
        self.assertIn("error", n.set_url("https://example.com/hook"))
        self.assertFalse(n.send("x"))
        self.assertEqual(sent, [])

    def test_stored_encrypted_never_echoed_and_sent_without_mentions(self):
        n, store, sent = self._notifier()
        self.assertEqual(n.set_url(HOOK), {"ok": True})
        self.assertNotIn(HOOK, json.dumps(n.status()))
        self.assertEqual((n.status()["set"], n.status()["source"]), (True, "store"))
        with open(store.path, "rb") as fh:
            raw = fh.read()
        self.assertNotIn(b"discord.com", raw)                                       # encrypted on disk
        self.assertEqual(SecretStore(store.path, "tok").get_misc("discordWebhook"), HOOK)
        self.assertTrue(n.send("밴 감지 @everyone"))
        n.flush()
        self.assertEqual(sent[0][0], HOOK)
        self.assertEqual(sent[0][1]["allowed_mentions"], {"parse": []})
        self.assertIsNotNone(n.status()["okAt"])
        n.clear()
        self.assertFalse(n.status()["set"])

    def test_env_variable_works_and_errors_never_carry_the_url(self):
        n, store, sent = self._notifier(env=HOOK, answers=[(404, None)])
        self.assertEqual((n.status()["set"], n.status()["source"]), (True, "env"))
        n.send("x"); n.flush()
        self.assertEqual(n.status()["err"], "HTTP 404")
        def boom(url, payload, timeout=10.0):
            raise OSError("cannot reach " + url)
        n2 = Notifier(None, HOOK, post=boom)
        n2.send("x"); n2.flush()
        self.assertEqual(n2.status()["err"], "OSError")
        self.assertNotIn("webhooks", json.dumps(n2.status()))
        self.assertIn("not a Discord", Notifier(None, "https://example.com/x").status()["err"])

    def test_fleet_action_and_views_never_return_the_url(self):
        farm, fl, clock = make()
        n, store, sent = self._notifier()
        fl.hook = n
        r = fl.hook_action({"action": "set", "url": HOOK})
        self.assertTrue(r["ok"])
        self.assertTrue(fl.hook_action({"action": "test"})["ok"])
        n.flush()
        self.assertEqual(len(sent), 1)
        blob = json.dumps([r, fl.public_state("attention"), fl.public_state("all"), farm.s, fl.export_layout()])
        self.assertNotIn("webhooks/", blob)
        self.assertNotIn("a" * 30, blob)
        self.assertIn("error", fl.hook_action({"action": "set", "url": "https://evil.example/api/webhooks/1/x"}))


class DailyHours(unittest.TestCase):
    SEED = "daily-hours-1"

    def _seat(self):
        farm, fl, clock = make(accounts=3, proxies=1, groups=1, sessions=1, seed=self.SEED)
        farm.update_settings({"waitHours": 400})             # (the tests below walk over several days: stay WAIT unless a test says so)
        tower(fl)
        slot = fl._pc_slots(1)[0]
        return farm, fl, clock, slot

    def _open_block(self, fl, clock, slot, login=None, left=5 * HOUR, after=5 * 60_000):
        """Walk the clock to a moment inside a block (of `login`) that still lasts `left`, with 00:00 UTC also that far away."""
        for _ in range(20000):
            cur = fl._locate(slot, clock.t)["cur"]
            if cur and clock.t - cur["start"] > after and min(cur["end"], (clock.t // DAY + 1) * DAY) - clock.t > left \
                    and (login is None or slot["members"][cur["idx"]] == login):
                return cur
            clock.t += 60_000
        raise AssertionError("no block")

    def _play(self, fl, clock, pid, minutes, level=None, char="Abc", step=30_000):
        cmd = None
        for _ in range(int(minutes * 60_000 / step)):
            clock.t += step
            body = {"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD", "charName": char}
            if level is not None:
                body["level"] = level
            cmd = fl.report(body)["cmd"]
            if cmd["action"] == "finish":
                break
        return cmd

    def _start(self, fl, clock, slot, level=15):
        cur = self._open_block(fl, clock, slot)
        login = slot["members"][cur["idx"]]
        pid = fl.f["roster"][login]["profileId"]
        fl.hello({"pc": 1, "current": pid, "classes": ["Hero"], "stage": "LOGIN"})
        cmd = fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "LOGIN"})["cmd"]
        self.assertEqual(cmd["action"], "level")
        fl.report({"pc": 1, "event": "char_created", "account": pid, "charName": "Abc", "class": "Hero"})
        return cur, login, pid

    def test_after_the_target_level_one_to_two_more_hours_then_stop_for_the_day(self):
        farm, fl, clock, slot = self._seat()
        cur, login, pid = self._start(fl, clock, slot)
        a = farm.s["accounts"][str(pid)]
        cmd = self._play(fl, clock, pid, 1, level=15)
        self.assertEqual((a["state"], cmd["action"]), ("WAIT", "rest"))
        tail = a["tailUntil"] - a["waitSince"]
        self.assertTrue(60 * 60_000 <= tail <= 120 * 60_000 + 60_000, tail)
        t0 = clock.t
        cmd = self._play(fl, clock, pid, 200, level=16)
        self.assertEqual((cmd["action"], cmd["reason"]), ("finish", "daily_cap"))
        self.assertTrue(60 * 60_000 - 120_000 <= clock.t - t0 <= 120 * 60_000 + 120_000, clock.t - t0)
        self.assertEqual(a["activity"], "idle")
        self.assertEqual(a["waitUntil"] - a["waitSince"], 400 * HOUR)               # the wait counts from reaching the target (72 h by default)
        self.assertFalse(fl._can_play(login, clock.t))                              # ... and nothing more that UTC day
        self.assertTrue(fl._can_play(login, (clock.t // DAY + 1) * DAY + 1))

    def test_wait_account_plays_two_to_four_hours_per_utc_day(self):
        farm, fl, clock, slot = self._seat()
        cur, login, pid = self._start(fl, clock, slot)
        a = farm.s["accounts"][str(pid)]
        self._play(fl, clock, pid, 1, level=15)
        a["tailUntil"] = None; a["dayDone"] = None                                  # (skip the post-target hours: a plain WAIT day)
        for day in range(2):
            clock.t = (clock.t // DAY + 1) * DAY + 60_000                           # a new UTC day
            cur = self._open_block(fl, clock, slot, login, left=4 * HOUR)
            cap = fl._day_cap(a, login, clock.t)
            self.assertTrue(120 * 60_000 <= cap <= 240 * 60_000, cap)
            self.assertEqual(cap, fl._day_cap(a, login, clock.t + HOUR))            # fixed for the day
            fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD", "level": 16, "charName": "Abc"})
            t0 = clock.t
            cmd = self._play(fl, clock, pid, 300, level=16)
            self.assertEqual((cmd["action"], cmd["reason"]), ("finish", "daily_cap"))
            self.assertTrue(abs((clock.t - t0) - cap) <= 60_000, (clock.t - t0, cap))
            self.assertEqual(a["state"], "WAIT")

    def test_the_rest_of_the_block_goes_to_the_next_account_that_may_play(self):
        farm, fl, clock, slot = self._seat()
        cur, login, pid = self._start(fl, clock, slot)
        a = farm.s["accounts"][str(pid)]
        self._play(fl, clock, pid, 1, level=15)
        cmd = self._play(fl, clock, pid, 200, level=16)
        self.assertEqual(cmd["reason"], "daily_cap")
        now = clock.t
        cur = fl._locate(slot, now)["cur"]
        self.assertEqual(slot["members"][cur["idx"]], login)                         # still its own block: the next account takes over
        nxt = slot["members"][(cur["idx"] + 1) % 3]
        self.assertEqual(fl._turn(slot, now), nxt)
        fl.f["pcs"]["1"]["web"] = now
        self.assertEqual(fl.web_launch(), [])                                       # ... but not while the first client still reports
        clock.t += fleet.ALIVE_MS + fleet.SPREAD_MAX_MS + 1000
        fl.f["pcs"]["1"]["web"] = clock.t
        self.assertEqual([x["login"] for x in fl.web_launch()], [nxt])
        self.assertEqual(fl.public_state("part", 1)["slots"][0]["turn"], slot["members"].index(nxt))

    def test_ready_account_stops_after_eight_hours_a_day_and_keeps_its_class(self):
        farm, fl, clock, slot = self._seat()
        cur, login, pid = self._start(fl, clock, slot)
        a = farm.s["accounts"][str(pid)]
        self._play(fl, clock, pid, 1, level=15)
        clock.t = a["waitUntil"] + 1000                                             # the wait is over: READY
        fl.public_state("main")
        self.assertEqual(a["state"], "ON")
        clock.t = (clock.t // DAY + 1) * DAY + 60_000
        self._open_block(fl, clock, slot, login, left=HOUR)
        cmd = fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "LOGIN"})["cmd"]
        self.assertEqual((cmd["action"], cmd["needCreate"], cmd["target"]), ("level", True, 20))
        cls = cmd["class"]
        fl.report({"pc": 1, "event": "char_created", "account": pid, "charName": "Run1", "class": "Bishop"})
        a["dayMs"] = 8 * HOUR - 10 * 60_000                                         # (has played 7 h 50 min today)
        cmd = self._play(fl, clock, pid, 30, level=17, char="Run1")
        self.assertEqual((cmd["action"], cmd["reason"]), ("finish", "daily_cap"))
        self.assertTrue(8 * HOUR <= a["dayMs"] <= 8 * HOUR + 60_000)
        self.assertEqual((a["run"]["class"], a["mainChar"]), (cls, "Abc"))           # pinned for the run; the 15-level main is untouched
        clock.t = (clock.t // DAY + 1) * DAY + 60_000                               # next UTC day: it goes on, same class
        self._open_block(fl, clock, slot, login, left=HOUR)
        cmd = fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD", "level": 17, "charName": "Run1"})["cmd"]
        self.assertEqual((cmd["action"], cmd["class"], cmd["charName"]), ("level", cls, "Run1"))

    def test_time_without_reports_is_not_counted(self):
        farm, fl, clock, slot = self._seat()
        cur, login, pid = self._start(fl, clock, slot)
        a = farm.s["accounts"][str(pid)]
        self._play(fl, clock, pid, 5, level=3)
        played = a["dayMs"]
        clock.t += 40 * 60_000                                                      # the client was closed for 40 minutes
        fl.report({"pc": 1, "event": "heartbeat", "account": pid, "stage": "FIELD", "level": 3, "charName": "Abc"})
        self.assertLessEqual(a["dayMs"], played)                                    # (0 if that pause crossed 00:00 UTC)

class Export(unittest.TestCase):
    """Stored accounts leave the server only as "id:pw" lines, only with the separate EXPORT_KEY."""

    def test_export_needs_the_separate_key(self):
        _, fl, _ = make(accounts=6)
        self.assertEqual(fl.secrets_export({"key": "x"}, None), {"error": "export_disabled"})       # no EXPORT_KEY configured
        self.assertEqual(fl.secrets_export({"key": "nope"}, "k1")["error"], "bad_key")
        out = fl.secrets_export({"key": "k1"}, "k1")
        self.assertEqual(out["count"], 6)
        self.assertEqual(out["text"].splitlines(), [f"acc{i}@mail.com:PW{i}" for i in range(6)])
        self.assertIn("내보내기", fl.f["audit"][-1]["msg"])
        self.assertNotIn("PW0", json.dumps(fl.f["audit"]))                                          # the audit trail never holds a password

    def test_five_wrong_keys_lock_it(self):
        _, fl, _ = make(accounts=6)
        for _ in range(5):
            self.assertEqual(fl.secrets_export({"key": "bad"}, "k1")["error"], "bad_key")
        self.assertEqual(fl.secrets_export({"key": "k1"}, "k1")["error"], "locked")                 # even the right key is refused for now


class Migration(unittest.TestCase):
    def test_accounts_saved_by_older_versions_get_the_new_keys(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "farm_state.json")
        old = {"accounts": {"7": {"id": "7", "name": "a@b.c", "enabled": True, "state": "ON", "activity": "leveling", "class": "Hero",
                                  "charName": "Old", "level": 9, "needCreate": False, "waitSince": None, "waitUntil": None},
                            "8": "garbage"}}
        with open(path, "w") as fh:
            json.dump(old, fh)
        farm = FarmStore(path, clock=Clock())
        farm.hello({"classes": ["Hero", "Paladin"]})
        a = farm.s["accounts"]["7"]
        self.assertNotIn("8", farm.s["accounts"])
        for key in ("fails", "cycles", "restDone", "run", "runDone", "mainChar", "note", "proxyId"):
            self.assertIn(key, a)
        self.assertEqual(a["activity"], "idle")                                     # old cycle "ON = level to 15 again" is not continued
        cmd = farm.decide("7")
        self.assertEqual((cmd["action"], cmd["target"], cmd["needCreate"]), ("level", 20, True))
        self.assertEqual(a["mainChar"], "Old")
        farm.report({"account": "7", "event": "error", "code": "x", "msg": "boom"})  # used to raise KeyError('fails') on such a record
        self.assertEqual(a["fails"], 1)
        for _ in range(5):                                                         # a job profile not made yet: wait, never an ERROR / closed game
            farm.report({"account": "7", "event": "error", "code": "profile_missing", "msg": "settings profile '궁수' not found"})
        self.assertEqual((a["fails"], a["state"] != "ERROR"), (1, True))
        self.assertIn("궁수", a["note"])

    def test_a_damaged_state_file_is_set_aside_not_overwritten(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "farm_state.json")
        with open(path, "w") as fh:
            fh.write('{"accounts": {"1": {"id": "1", "na')                          # cut off in the middle
        farm = FarmStore(path, clock=Clock())
        self.assertEqual(farm.s["accounts"], {})
        self.assertTrue(farm.persist["loadError"])
        kept = [n for n in os.listdir(d) if ".bad-" in n]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(d, kept[0])) as fh:
            self.assertIn('"na', fh.read())                                         # the damaged file is still there to recover from
        self.assertFalse(FarmStore(os.path.join(d, "missing.json"), clock=Clock()).persist["loadError"])   # no file at all is a normal first start

    def test_fleet_keys_added_later_are_filled_in(self):
        farm = FarmStore(None, clock=Clock())
        farm.s["fleet"] = {"seed": "abc", "prov": {"on": False}, "halt": {}}
        fl = Fleet(farm)
        self.assertEqual(fl._prov_status()["hour"], 0)
        self.assertFalse(fl.public_state("all")["halt"]["on"])
        self.assertEqual(fl.public_state("attention")["attention"]["groups"], [])

    def test_reset_and_unban_leave_no_half_run_behind(self):
        farm = FarmStore(None, clock=Clock())
        farm.hello({"accounts": [{"id": 1, "name": "a"}], "classes": ["Hero"], "current": 1})
        a = farm.s["accounts"]["1"]
        a["charName"] = "Main"
        farm.account_action({"id": 1, "action": "mark_on"})
        self.assertEqual(farm.decide("1")["target"], 20)
        self.assertIn("error", farm.account_action({"id": 1, "action": "next_run"}))   # a run in progress keeps its class
        farm.account_action({"id": 1, "action": "reset"})
        self.assertEqual((a["state"], a["run"], a["runDone"], a["mainChar"]), ("NEW", None, False, None))
        self.assertEqual(farm.decide("1")["target"], 15)


if __name__ == "__main__":
    unittest.main()
