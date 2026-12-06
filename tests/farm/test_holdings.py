"""보유 현황: meso + watched items of every reporting game, item names remembered by id, prices joined by name.
Run: python3 tests/farm/test_holdings.py"""
import json, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from farm import FarmStore
from fleet import Fleet
from holdings import scroll_ko, SEED, DEFAULT_NAMES
from test_nopc import make


class Prices:                                   # stands in for market.Market: only .s is read
    def __init__(self):
        self.s = {"fetchedAt": 111, "items": [{"n": "Hat Accuracy Scroll: Greater", "p": 4000, "p25": 3400, "p75": 4999, "ask": 3999, "sold": 35008},
                                              {"n": "Claw Attack Scroll: Intermediate", "p": 150000}, {"n": "Red Potion", "p": 35}]}


def hb(aid, meso=None, inv=None, **kw):
    b = {"event": "heartbeat", "account": aid, "stage": "FIELD", "level": 20, "charName": f"C{aid}", "ch": 1, "map": 100, "ctl": 7, "role": "worker"}
    if meso is not None:
        b["meso"] = meso
    if inv is not None:
        b["inv"] = inv
    b.update(kw)
    return b


TOWER = {"pc": 1, "role": "tower", "event": "heartbeat", "account": 999, "stage": "FIELD", "ctl": 7, "ch": 1, "map": 100, "charName": "Tower", "x": 0, "y": 0}


def setup():
    farm, fl, clock, profs = make()
    fl.market = Prices()
    for pid in (100, 101):
        fl.hello({"current": pid, "stage": "FIELD", "classes": ["Hero"], "ctl": 7, "role": "worker"})
    return farm, fl, clock


class Counting(unittest.TestCase):
    def test_the_owners_list_is_there_from_the_start(self):
        farm, fl, clock = setup()
        w = fl.public_state("wealth")["wealth"]
        self.assertEqual({i["id"] for i in w["items"] if i["id"] is not None}, set(SEED))
        row = next(i for i in w["items"] if i["id"] == 2040002)
        self.assertEqual((row["en"], row["ko"], row["koAuto"], row["total"]), ("Hat Accuracy Scroll: Greater", "투구 명중 주문서 10%", True, 0))
        self.assertEqual(row["price"], {"p": 4000, "p25": 3400, "p75": 4999, "ask": 3999, "sold": 35008})      # matched by the English name
        self.assertEqual((w["meso"], w["n"], w["auto"]), ({"tower": 0, "workers": 0, "total": 0}, 0, True))

    def test_meso_and_items_are_added_up_per_role_and_slots_do_not_matter(self):
        farm, fl, clock = setup()
        fl.report(hb(100, meso=146937, inv=[{"id": 2040002, "n": 7, "nm": "Hat Accuracy Scroll: Greater"}, {"id": 2040002, "n": 3, "nm": "Hat Accuracy Scroll: Greater"},
                                            {"id": 2044701, "n": 2, "nm": "Claw Attack Scroll: Intermediate"}, {"id": 2000000, "n": 50, "nm": "Red Potion"}]))
        fl.report(hb(101, meso=5000, inv=[{"id": 2040002, "n": 1, "nm": "Hat Accuracy Scroll: Greater"}]))
        fl.report(dict(TOWER, meso=2_000_000, inv=[{"id": 2044701, "n": 5, "nm": "Claw Attack Scroll: Intermediate"}]))
        w = fl.public_state("wealth")["wealth"]
        self.assertEqual(w["meso"], {"tower": 2_000_000, "workers": 151937, "total": 2_151_937})
        hat = next(i for i in w["items"] if i["id"] == 2040002)
        claw = next(i for i in w["items"] if i["id"] == 2044701)
        self.assertEqual((hat["total"], hat["tower"], hat["workers"], hat["holders"], hat["value"]), (11, 0, 11, 2, 44000))
        self.assertEqual((claw["total"], claw["tower"], claw["workers"], claw["holders"], claw["value"]), (7, 5, 2, 2, 1_050_000))
        self.assertEqual((w["itemsValue"], w["grand"]), (1_094_000, 2_151_937 + 1_094_000))
        self.assertEqual(w["items"][0]["id"], 2044701)                                   # worth the most first
        self.assertNotIn(2000000, {i["id"] for i in w["items"]})                         # a potion is not on the list ...
        self.assertEqual(fl.f["items"]["names"]["2000000"], {"en": "Red Potion"})        # ... but its name is remembered by id
        chars = w["chars"]
        self.assertEqual([(c["role"], c["login"], c["char"], c["meso"]) for c in chars],
                         [("tower", "타워", "Tower", 2_000_000), ("worker", "user0@mail.com", "C100", 146937), ("worker", "user1@mail.com", "C101", 5000)])
        self.assertEqual(chars[1]["items"], {"2040002": 10, "2044701": 2})
        self.assertEqual((chars[1]["value"], chars[1]["live"], w["live"]), (10 * 4000 + 2 * 150000, True, 3))

    def test_a_scroll_nobody_listed_joins_by_itself_and_auto_can_be_switched_off(self):
        farm, fl, clock = setup()
        fl.report(hb(100, meso=1, inv=[{"id": 2040501, "n": 4, "nm": "Overall Armor DEX Scroll: Intermediate"}]))
        w = fl.public_state("wealth")["wealth"]
        row = next(i for i in w["items"] if i["id"] == 2040501)
        self.assertEqual((row["total"], row["ko"], row["price"]), (4, "전신 갑옷 민첩 주문서 60%", None))      # no price for it in the file: shown without one
        self.assertEqual(fl.items_set({"action": "auto", "on": False}), {"ok": True})
        fl.report(hb(100, meso=1, inv=[{"id": 2040999, "n": 1, "nm": "Shield Magic Def. Scroll: Lesser"}]))
        self.assertNotIn(2040999, fl.f["items"]["watch"])

    def test_meso_alone_keeps_the_last_bag_and_a_closed_game_stays_in_the_sum(self):
        farm, fl, clock = setup()
        fl.report(hb(100, meso=100, inv=[{"id": 2040002, "n": 7, "nm": "Hat Accuracy Scroll: Greater"}]))
        fl.report(hb(100, meso=250))
        clock.t += 3600_000                                                              # the game closed an hour ago
        w = fl.public_state("wealth")["wealth"]
        c = w["chars"][0]
        self.assertEqual((c["meso"], c["items"], c["live"], w["live"], w["meso"]["total"]), (250, {"2040002": 7}, False, 0, 250))
        fl.report(hb(100, meso=300, inv=[]))                                             # the bag is empty now
        self.assertEqual(fl.public_state("wealth")["wealth"]["chars"][0]["items"], {})

    def test_a_game_that_is_no_account_and_no_tower_is_not_counted_and_bad_values_are_dropped(self):
        farm, fl, clock = setup()
        fl.report(hb(424242, meso=999))
        fl.report(hb(100, meso="x", inv="y"))
        fl.report(hb(100, meso=-5, inv=[{"id": "a", "n": 1}, {"id": 2040002, "n": -1}, {"id": 2040002, "n": 2, "nm": 7}, "x", None, {"id": 2040002, "n": 1.0, "nm": "<b>x</b>\x00"}]))
        w = fl.public_state("wealth")["wealth"]
        self.assertEqual(w["n"], 1)
        self.assertEqual(w["chars"][0]["items"], {"2040002": 3})
        self.assertEqual(fl.f["items"]["names"]["2040002"]["en"], "<b>x</b>")            # stored as text (the page escapes it); control characters cut


class Asking(unittest.TestCase):
    def test_the_server_asks_for_the_bag_it_does_not_have_and_only_new_scripts(self):
        farm, fl, clock = setup()                                                         # (the hello in setup was already asked)
        self.assertNotIn("wantInv", fl.report(hb(100, meso=1)))                           # asked a moment ago
        clock.t += 61_000
        self.assertTrue(fl.report(hb(100, meso=1)).get("wantInv"))
        self.assertNotIn("wantInv", fl.report(hb(100, meso=1, inv=[])))
        clock.t += 300_000
        self.assertNotIn("wantInv", fl.report(hb(100, meso=1)))                           # it has the bag
        self.assertNotIn("wantInv", fl.report(hb(101, meso=1, ctl=6)))                    # an older script cannot answer
        clock.t += 1
        self.assertEqual(fl.items_set({"action": "watch", "ids": [2000000]}), {"ok": True})
        clock.t += 61_000
        self.assertTrue(fl.report(hb(100, meso=1)).get("wantInv"))                        # the list changed: counts of the new id are needed
        self.assertTrue(fl.report(dict(TOWER, meso=1)).get("wantInv"))


class LeanReport(unittest.TestCase):
    def test_the_reply_names_the_ids_to_count_besides_the_scrolls(self):
        farm, fl, clock = setup()
        clock.t += 61_000
        r = fl.hello({"current": 100, "stage": "FIELD", "classes": ["Hero"], "ctl": 7, "role": "worker"})
        self.assertEqual(r["invIds"], [])                                              # the list is all scrolls: a controller sends those by itself
        fl.report(hb(100, meso=1, inv=[]))
        self.assertNotIn("invIds", fl.report(hb(100, meso=1)))                         # not with every heartbeat
        fl.items_set({"action": "watch", "ids": [2000000, 4010000]})
        clock.t += 61_000
        r = fl.report(hb(100, meso=1))
        self.assertEqual((r.get("wantInv"), r["invIds"]), (True, [2000000, 4010000]))  # the list changed: asked again, with the ids
        fl.report(hb(100, meso=1, inv=[{"id": 2000000, "n": 5, "nm": "Red Potion"}, {"id": 4010000, "n": 1, "nm": "Scroll Crafting Catalyst"}]))
        self.assertEqual(fl.hello({"current": 100, "stage": "FIELD", "classes": ["Hero"], "ctl": 7, "role": "worker"})["invIds"], [2000000])   # the other one is named "Scroll..."
        self.assertNotIn("invIds", fl.hello({"current": 101, "stage": "FIELD", "classes": ["Hero"], "ctl": 6, "role": "worker"}))            # an older script

    def test_an_item_the_owner_took_off_does_not_come_back_by_itself(self):
        farm, fl, clock = setup()
        bag = [{"id": 2030000, "n": 3, "nm": "Return Scroll - Nearest Town"}]
        fl.report(hb(100, meso=1, inv=bag))
        self.assertIn(2030000, fl.f["items"]["watch"])                                 # named "Scroll": joined by itself
        fl.items_set({"action": "unwatch", "id": 2030000})
        fl.report(hb(100, meso=1, inv=bag))
        self.assertNotIn(2030000, fl.f["items"]["watch"])
        fl.items_set({"action": "watch", "ids": [2030000]})                            # the owner puts it back
        fl.report(hb(100, meso=1, inv=bag))
        self.assertEqual(fl.public_state("wealth")["wealth"]["chars"][0]["items"], {"2030000": 3})


class Actions(unittest.TestCase):
    def test_watch_unwatch_names_forget(self):
        farm, fl, clock = setup()
        fl.report(hb(100, meso=1, inv=[{"id": 2000000, "n": 50, "nm": "Red Potion"}, {"id": 2040002, "n": 7, "nm": "Hat Accuracy Scroll: Greater"}]))
        for bad in ({"action": "watch", "ids": []}, {"action": "watch", "ids": ["x"]}, {"action": "watch", "ids": [1, 0]}, {"action": "unwatch", "id": 5},
                    {"action": "ko", "id": "x"}, {"action": "forget", "aid": "nope"}, {"action": "nope"}):
            self.assertIn("error", fl.items_set(bad), bad)
        fl.items_set({"action": "watch", "ids": [2000000, "2000001"]})
        fl.report(hb(100, meso=1, inv=[{"id": 2000000, "n": 50, "nm": "Red Potion"}]))
        w = fl.public_state("wealth")["wealth"]
        pot = next(i for i in w["items"] if i["id"] == 2000000)
        self.assertEqual((pot["total"], pot["ko"], pot["koAuto"], pot["price"], pot["value"]), (50, "", False, {"p": 35}, 1750))
        fl.items_set({"action": "ko", "id": 2000000, "ko": " 빨간 포션\n"})
        fl.items_set({"action": "ko", "id": 2040002, "ko": "투구 명중 10퍼"})
        w = fl.public_state("wealth")["wealth"]
        self.assertEqual(next(i for i in w["items"] if i["id"] == 2000000)["ko"], "빨간 포션")
        hat = next(i for i in w["items"] if i["id"] == 2040002)
        self.assertEqual((hat["ko"], hat["koAuto"]), ("투구 명중 10퍼", False))             # the owner's name wins over the automatic one
        fl.items_set({"action": "ko", "id": 2040002, "ko": ""})
        self.assertTrue(next(i for i in fl.public_state("wealth")["wealth"]["items"] if i["id"] == 2040002)["koAuto"])
        fl.items_set({"action": "unwatch", "id": 2000000})
        w = fl.public_state("wealth")["wealth"]
        self.assertNotIn(2000000, {i["id"] for i in w["items"]})
        self.assertEqual(fl.items_set({"action": "forget", "aid": "100"}), {"ok": True})
        self.assertEqual(fl.public_state("wealth")["wealth"]["n"], 0)

    def test_names_the_list_and_the_last_counts_survive_a_restart(self):
        farm, fl, clock = setup()
        fl.report(hb(100, meso=777, inv=[{"id": 2040002, "n": 7, "nm": "Hat Accuracy Scroll: Greater"}, {"id": 2000000, "n": 1, "nm": "Red Potion"}]))
        fl.items_set({"action": "ko", "id": 2000000, "ko": "빨간 포션"})
        farm2 = FarmStore(None, clock=clock); farm2.s = json.loads(json.dumps(farm.s))
        fl2 = Fleet(farm2); fl2.market = Prices()
        w = fl2.public_state("wealth")["wealth"]
        self.assertEqual((w["meso"]["total"], w["chars"][0]["items"], w["chars"][0]["login"]), (777, {"2040002": 7}, "user0@mail.com"))
        self.assertEqual(fl2.f["items"]["names"]["2000000"], {"en": "Red Potion", "ko": "빨간 포션"})


class ByName(unittest.TestCase):
    """Items wanted by name: shown from the start with their price, bound to the id the first report shows. No id is guessed."""
    def test_the_21_run_items_are_listed_from_the_start_without_made_up_ids(self):
        farm, fl, clock = setup()
        fl.market.s["items"] += [{"n": "Pan Lid", "p": 180000, "p25": 120000, "p75": 239999, "sold": 11214}, {"n": "Earring INT Scroll: Intermediate", "p": 149999.5},
                                 {"n": "Dagger Attack Scroll: Intermediate", "p": 699999}]
        self.assertEqual(len(DEFAULT_NAMES), 20)                                        # Jane's 14 + 4 earring scrolls + Pan Lid + Work Gloves
        w = fl.public_state("wealth")["wealth"]
        pend = {i["en"]: i for i in w["items"] if i["id"] is None}
        self.assertEqual(len(w["items"]), 23 + 10)                                      # 10 of the 20 names are in the owner's list already (by id): no second row
        self.assertEqual(set(pend), {"One-Handed Blunt Weapon Attack Scroll: Intermediate", "Dagger Attack Scroll: Intermediate", "Crossbow Attack Scroll: Intermediate",
                                     "Staff Magic Attack Scroll: Intermediate", "Earring INT Scroll: Intermediate", "Earring STR Scroll: Intermediate",
                                     "Earring DEX Scroll: Intermediate", "Earring LUK Scroll: Intermediate", "Pan Lid", "Work Gloves"})
        lid = pend["Pan Lid"]
        self.assertEqual((lid["ko"], lid["koAuto"], lid["total"], lid["value"], lid["price"]["p"], lid["pending"]), ("냄비 뚜껑", True, 0, 0, 180000, True))
        self.assertEqual((pend["Earring INT Scroll: Intermediate"]["ko"], pend["Work Gloves"]["ko"], pend["Work Gloves"]["price"], pend["Work Gloves"]["value"]),
                         ("귀고리 지력 주문서 60%", "노가다 목장갑", None, None))
        self.assertEqual(pend["Dagger Attack Scroll: Intermediate"]["ko"], "단검 공격력 주문서 60%")
        self.assertEqual(w["itemsValue"], 0)

    def test_a_reported_item_with_a_wanted_name_gets_its_id_even_with_auto_off(self):
        farm, fl, clock = setup()
        fl.market.s["items"] += [{"n": "Pan Lid", "p": 180000}, {"n": "Earring LUK Scroll: Intermediate", "p": 150000}]
        fl.items_set({"action": "auto", "on": False})
        fl.report(hb(100, meso=1, ctl=8, inv=[{"id": 91, "n": 2, "nm": "Pan Lid"}, {"id": 92, "n": 3, "nm": "Earring LUK Scroll: Intermediate"},
                                               {"id": 93, "n": 1, "nm": "Some Other Scroll: Lesser"}]))
        w = fl.public_state("wealth")["wealth"]
        by = {i["en"]: i for i in w["items"]}
        self.assertEqual((by["Pan Lid"]["id"], by["Pan Lid"]["total"], by["Pan Lid"]["value"]), (91, 2, 360000))
        self.assertEqual((by["Earring LUK Scroll: Intermediate"]["id"], by["Earring LUK Scroll: Intermediate"]["value"]), (92, 450000))
        self.assertNotIn("Some Other Scroll: Lesser", by)                               # auto is off and nobody asked for it
        self.assertEqual(len([i for i in w["items"] if i["en"] == "Pan Lid"]), 1)        # the name row became the id row
        self.assertEqual(w["itemsValue"], 810000)

    def test_the_reply_names_what_to_count_by_name_only_to_new_scripts(self):
        farm, fl, clock = setup()
        clock.t += 61_000
        r = fl.hello({"current": 100, "stage": "FIELD", "classes": ["Hero"], "ctl": 8, "role": "worker"})
        self.assertEqual((r["invIds"], r["invNames"]), ([], ["pan lid", "work gloves"]))       # the scrolls need no naming: a controller sends those by itself
        self.assertNotIn("invNames", fl.hello({"current": 101, "stage": "FIELD", "classes": ["Hero"], "ctl": 7, "role": "worker"}))
        fl.report(hb(100, meso=1, ctl=8, inv=[{"id": 91, "n": 1, "nm": "Pan Lid"}]))
        clock.t += 61_000
        r = fl.hello({"current": 100, "stage": "FIELD", "classes": ["Hero"], "ctl": 8, "role": "worker"})
        self.assertEqual((r["invIds"], r["invNames"]), ([91], ["work gloves"]))          # known now: asked for by its id

    def test_names_can_be_added_and_taken_off_and_stay_off(self):
        farm, fl, clock = setup()
        for bad in ({"action": "watch", "names": []}, {"action": "watch", "names": ["123"]}, {"action": "watch", "names": [5]}, {"action": "unname", "name": "Nope"}):
            self.assertIn("error", fl.items_set(bad), bad)
        self.assertEqual(fl.items_set({"action": "watch", "names": ["Ilbi Throwing-Stars"]}), {"ok": True})
        self.assertIn("ilbi throwing-stars", fl.hold.extra_names())
        fl.report(hb(100, meso=1, ctl=8, inv=[{"id": 2000000, "n": 5, "nm": "Red Potion"}]))
        fl.items_set({"action": "watch", "names": ["red potion"]})                      # its id is known from an earlier report: watched at once
        self.assertIn(2000000, fl.f["items"]["watch"])
        self.assertEqual(fl.items_set({"action": "unname", "name": "pan lid"}), {"ok": True})
        self.assertNotIn("Pan Lid", {i["en"] for i in fl.public_state("wealth")["wealth"]["items"]})
        fl.report(hb(100, meso=1, ctl=8, inv=[{"id": 91, "n": 1, "nm": "Work Gloves"}]))
        fl.items_set({"action": "unwatch", "id": 91})                                    # taken off by its id: the name does not come back as an empty row
        self.assertNotIn("Work Gloves", {i["en"] for i in fl.public_state("wealth")["wealth"]["items"]})
        farm2 = FarmStore(None, clock=clock); farm2.s = json.loads(json.dumps(farm.s))
        fl2 = Fleet(farm2); fl2.market = Prices()
        names = {i["en"] for i in fl2.public_state("wealth")["wealth"]["items"]}
        self.assertTrue("Pan Lid" not in names and "Work Gloves" not in names and "Ilbi Throwing-Stars" in names)      # ... also after a restart
        fl2.items_set({"action": "watch", "names": ["Pan Lid"]})                         # the owner puts it back
        self.assertIn("Pan Lid", {i["en"] for i in fl2.public_state("wealth")["wealth"]["items"]})

    def test_a_state_saved_before_this_version_gets_the_names_once(self):
        farm, fl, clock = setup()
        it = fl.f["items"]
        for k in ("wantNames", "skipNames", "namesV"):
            it.pop(k)
        farm2 = FarmStore(None, clock=clock); farm2.s = json.loads(json.dumps(farm.s))
        fl2 = Fleet(farm2)
        self.assertEqual(fl2.f["items"]["wantNames"], list(DEFAULT_NAMES))

    def test_equips_that_differ_in_their_options_are_shown_apart(self):
        farm, fl, clock = setup()
        fl.market.s["items"] += [{"n": "Work Gloves", "p": 1999}]
        fl.report(hb(100, meso=1, ctl=8, inv=[{"id": 91, "n": 3, "nm": "Work Gloves"}, {"id": 91, "n": 1, "nm": "Work Gloves", "o": "Critical Damage +1"},
                                               {"id": 91, "n": 1, "nm": "Work Gloves", "o": "+2"}]))
        fl.report({**TOWER, "ctl": 8, "meso": 5, "inv": [{"id": 91, "n": 2, "nm": "Work Gloves", "o": "Critical Damage +1"}]})
        wg = next(i for i in fl.public_state("wealth")["wealth"]["items"] if i["en"] == "Work Gloves")
        self.assertEqual((wg["total"], wg["tower"], wg["workers"], wg["value"]), (7, 2, 5, 7 * 1999))
        self.assertEqual(wg["opts"], [{"o": "Critical Damage +1", "n": 3}, {"o": "+2", "n": 1}])
        fl.report(hb(100, meso=1, ctl=8, inv=[{"id": 91, "n": 3, "nm": "Work Gloves"}]))                   # the special ones left this bag
        self.assertEqual(next(i for i in fl.public_state("wealth")["wealth"]["items"] if i["en"] == "Work Gloves")["opts"], [{"o": "Critical Damage +1", "n": 2}])


class GroupProfit(unittest.TestCase):
    def test_each_group_is_worth_its_accounts_and_the_change_per_day_is_kept(self):
        farm, fl, clock = setup()
        fl.f["groups"] = [{"id": 7, "bundle": 1, "n": 1, "accounts": ["user0@mail.com", "user1@mail.com", "user2@mail.com"], "proxy": "1.1.1.1:1"},
                          {"id": 8, "bundle": 1, "n": 2, "accounts": ["user3@mail.com"], "proxy": "1.1.1.2:1"}]
        hat = [{"id": 2040002, "n": 2, "nm": "Hat Accuracy Scroll: Greater"}]       # 4,000 each
        fl.report(hb(100, meso=10_000, inv=hat)); fl.report(hb(101, meso=5_000, inv=[]))
        w = fl.public_state("wealth")["wealth"]
        g = {r["name"]: r for r in w["groups"]}
        self.assertEqual((g["1-1"]["meso"], g["1-1"]["items"], g["1-1"]["total"], g["1-1"]["seen"], g["1-1"]["n"]), (15_000, 8_000, 23_000, 2, 3))
        self.assertEqual((g["1-2"]["total"], g["1-2"]["seen"], g["1-1"]["d1"]), (0, 0, None))
        self.assertEqual([r["name"] for r in w["groups"]], ["1-1", "1-2"])              # the most valuable first
        clock.t += 24 * 3600_000
        fl.report(hb(100, meso=40_000, inv=hat)); fl.report(hb(101, meso=5_000, inv=[]))
        w = fl.public_state("wealth")["wealth"]
        g = {r["name"]: r for r in w["groups"]}
        self.assertEqual((g["1-1"]["total"], g["1-1"]["d1"]), (53_000, 30_000))
        self.assertEqual([h["meso"] for h in w["hist"]], [15_000, 45_000])
        farm2 = FarmStore(None, clock=clock); farm2.s = json.loads(json.dumps(farm.s))
        self.assertEqual(len(Fleet(farm2).f["items"]["hist"]), 2)                    # the history survives a restart

    def test_lookup_puts_together_what_is_known_about_an_account(self):
        farm, fl, clock = setup()
        fl.f["groups"] = [{"id": 7, "bundle": 2, "n": 3, "accounts": ["user0@mail.com"], "proxy": "1.1.1.1:1"}]
        fl.report(hb(100, meso=12_345, inv=[{"id": 2040002, "n": 1, "nm": "Hat Accuracy Scroll: Greater"}]))
        self.assertEqual(fl.lookup("u"), {"error": "bad search"})
        r = fl.lookup("USER0")
        row = r["rows"][0]
        self.assertEqual((r["total"], row["login"], row["group"], row["meso"], row["items"], row["level"], row["char"], row["bad"]),
                         (1, "user0@mail.com", "2-3", 12_345, 4_000, 20, "C100", False))
        self.assertEqual(fl.lookup("mail.com")["total"], 10)
        self.assertEqual(len(fl.lookup("mail.com")["rows"]), 10)


class Names(unittest.TestCase):
    def test_korean_labels_for_scrolls(self):
        self.assertEqual(scroll_ko("Hat Accuracy Scroll: Greater"), "투구 명중 주문서 10%")          # the form NiaDB's Korean pages use
        self.assertEqual(scroll_ko("Hat Accuracy Scroll: Lesser"), "투구 명중 주문서 100%")
        self.assertEqual(scroll_ko("Cape Magic Def. Scroll: Lesser"), "망토 마법방어력 주문서 100%")
        self.assertEqual(scroll_ko("Wand Magic Attack Scroll: Intermediate"), "완드 마력 주문서 60%")
        self.assertEqual(scroll_ko("Two-handed Blunt Weapon Attack Scroll: Greater"), "두손둔기 공격력 주문서 10%")
        self.assertTrue(all(scroll_ko(n) for n in SEED.values()))
        for n in ("Red Potion", "Iron Ore", "Mystery Gadget Attack Scroll: Greater", "Hat Accuracy Scroll", "Hat Accuracy Scroll: Mythic", "", None):
            self.assertIsNone(scroll_ko(n), n)                                          # a word that is not in the list: no label is made up


if __name__ == "__main__":
    unittest.main()
