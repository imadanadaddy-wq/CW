"""보유 현황 in the real controller script against a fake Violet: meso with every report in the field, the counted part of the bag
(scrolls + the ids the server names) added up by item id when it changed or the server asks. Nothing else of the bag is sent. Needs `pip install lupa`. Run: python tests/farm/run_wealth_lua.py"""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
ns = {"__name__": "helper", "__file__": os.path.join(HERE, "run_tradetest_lua.py")}
exec(open(os.path.join(HERE, "run_tradetest_lua.py"), encoding="utf-8").read().split("# ---- 1. the normal run")[0], ns)
Game, check = ns["Game"], ns["check"]
IDLE = {"action": "idle", "reason": "hold"}
WORLD = r"""
W.meso = 146937
W.bag = { { id = 2040002, position = 28, count = 7, tab_id = 2, name = "Hat Accuracy Scroll: Greater" }, { id = 2044701, position = 19, count = 2, tab_id = 2, name = "Claw Attack Scroll: Intermediate" },
          { id = 2040002, position = 3, count = 5, tab_id = 2, name = "Hat Accuracy Scroll: Greater" }, { id = 1302000, position = 1, count = 0, tab_id = 1, name = "Sword" },
          { id = 2000000, position = 1, count = 80, tab_id = 2, name = "Red Potion" }, { id = 4010000, position = 2, count = 30, tab_id = 4, name = "Bronze Ore" } }
local player = { is_valid = function() return true end, get_name = function() return "Kim" end, get_level = function() return 7 end, get_meso = function() return W.meso end,
                 get_position = function() return { x = 1, y = 2 } end }
core.object_manager.get_local_player = function() return player end
core.inventory = { get_all_items = function() W.looks = (W.looks or 0) + 1; return W.bag end }
"""


def game(role="worker"):
    g = Game(role=role, cmd=IDLE)
    g.lua.execute(WORLD)
    return g


def run(g, seconds, want=False, ids=None, names=None):
    ans = json.dumps({"cmd": IDLE, "ops": [], **({"wantInv": True} if want else {}), **({"invIds": ids} if ids is not None else {}),
                      **({"invNames": names} if names is not None else {})})
    for _ in range(int(seconds * 10)):
        g.lua.globals().step(100, ans)


g = game()
run(g, 12)
beats = g.beats()
check(len(beats) >= 2 and all(b.get("meso") == 146937 for b in beats), "every heartbeat in the field carries the meso")
invs = [b["inv"] for b in beats if "inv" in b]
check(len(invs) == 1 and invs[0] == [{"id": 2040002, "n": 12, "nm": "Hat Accuracy Scroll: Greater"}, {"id": 2044701, "n": 2, "nm": "Claw Attack Scroll: Intermediate"}],
      f"only the scrolls are sent, once, added up by item id (slots do not matter); potions, ores and equips stay out ({invs[:1]})")
g.lua.execute("W.bag[5].count = 12; W.bag[6].count = 99")          # hunting: potions used, ore picked up
run(g, 130)
check(len([b for b in g.beats() if "inv" in b]) == 1, "potions and other items changing does not send the bag again")
run(g, 130)
check(len([b for b in g.beats() if "inv" in b]) == 1 and g.W.looks <= 7, "an unchanged bag is not sent again, and it is looked at about once a minute")
g.lua.execute("W.bag[2].count = 9; W.meso = 200000")
run(g, 70)
invs = [b["inv"] for b in g.beats() if "inv" in b]
check(len(invs) == 2 and {"id": 2044701, "n": 9, "nm": "Claw Attack Scroll: Intermediate"} in invs[1] and g.beats()[-1]["meso"] == 200000, "a changed bag is sent within a minute")
run(g, 12, want=True)
check(len([b for b in g.beats() if "inv" in b]) == 3, "the server asks (wantInv): the bag is sent again at once")
run(g, 30, want=True)
check(len([b for b in g.beats() if "inv" in b]) >= 4, "asked again: sent again")
run(g, 12)                                             # (the last ask is answered)
n = len([b for b in g.beats() if "inv" in b])
run(g, 680)
check(len([b for b in g.beats() if "inv" in b]) == n + 1, "at least every ten minutes the bag is sent even when nothing changed")

g = game()
run(g, 12, ids=[])
n = len([b for b in g.beats() if "inv" in b])
run(g, 70, ids=[4010000, 2000000])                       # the server names two more ids to count (the watch list has non-scroll items)
invs = [b["inv"] for b in g.beats() if "inv" in b]
check(len(invs) == n + 1 and {"id": 4010000, "n": 30, "nm": "Bronze Ore"} in invs[-1] and {"id": 2000000, "n": 80, "nm": "Red Potion"} in invs[-1] and len(invs[-1]) == 4,
      "ids the server names are counted too, and the bag is sent again when that list changes")
run(g, 130, ids=[2000000, 4010000])
check(len([b for b in g.beats() if "inv" in b]) == n + 1, "the same list again (any order): nothing is sent again")
run(g, 70, ids=[])
check(len([b["inv"] for b in g.beats() if "inv" in b][-1]) == 2, "the list is empty again: back to the scrolls only")

# ---- items the server lists by name (their id is not known yet), and what the documented fields say about an equip
g = game()
g.lua.execute("""
W.bag[#W.bag + 1] = { id = 91, position = 2, count = 1, tab_id = 1, name = "Pan Lid", potentials = {}, current_upgrade_count = 0 }
W.bag[#W.bag + 1] = { id = 92, position = 3, count = 1, tab_id = 1, name = "Work Gloves", potentials = {}, current_upgrade_count = 0 }
W.bag[#W.bag + 1] = { id = 92, position = 4, count = 1, tab_id = 1, name = "Work Gloves" }
W.bag[#W.bag + 1] = { id = 92, position = 5, count = 1, tab_id = 1, name = "Work Gloves", potentials = { "Critical Damage +1", "" }, current_upgrade_count = 0 }
W.bag[#W.bag + 1] = { id = 92, position = 6, count = 1, tab_id = 1, name = "Work Gloves", potentials = { "Critical Damage +1" }, current_upgrade_count = 2 }
""")
run(g, 12, names=[])
n = len([b for b in g.beats() if "inv" in b])
check(all(r["id"] not in (91, 92) for r in [b["inv"] for b in g.beats() if "inv" in b][-1]), "no names from the server: equips stay out, as before")
run(g, 70, names=["Pan Lid", "work gloves", 5, ""])
invs = [b["inv"] for b in g.beats() if "inv" in b]
rows = [r for r in invs[-1] if r["id"] in (91, 92)]
check(len(invs) == n + 1 and rows == [{"id": 91, "n": 1, "nm": "Pan Lid"}, {"id": 92, "n": 2, "nm": "Work Gloves"},
                                      {"id": 92, "n": 1, "nm": "Work Gloves", "o": "Critical Damage +1"}, {"id": 92, "n": 1, "nm": "Work Gloves", "o": "Critical Damage +1 / +2"}],
      f"named items are counted (any letter case), and equips of one id that differ in option lines / scroll count are sent apart ({rows})")
check(len(invs[-1]) == 6 and not any("o" in r for r in invs[-1] if r["id"] not in (91, 92)), "scrolls are sent as before, without an option text")
run(g, 130, names=["work gloves", "PAN LID"])
check(len([b for b in g.beats() if "inv" in b]) == n + 1, "the same names again (any order, any case): nothing is sent again")
g.lua.execute("W.bag[#W.bag].current_upgrade_count = 3")
run(g, 70, names=["work gloves", "PAN LID"])
last = [b["inv"] for b in g.beats() if "inv" in b]
check(len(last) == n + 2 and {"id": 92, "n": 1, "nm": "Work Gloves", "o": "Critical Damage +1 / +3"} in last[-1], "a scroll worked on one of them: the bag is sent again")
run(g, 70, names=[])
check(all(r["id"] not in (91, 92) for r in [b["inv"] for b in g.beats() if "inv" in b][-1]), "the names are gone from the reply: back to the scrolls only")

g = game(role="tower")
run(g, 12)
beats = g.beats()
check(all(b.get("role") == "tower" for b in beats) and beats[-1].get("meso") == 146937 and any("inv" in b for b in beats), "the tower reports its meso and its bag too")

g = game()
g.lua.execute("core.inventory.get_all_items = function() error('boom') end; core.object_manager.get_local_player().get_meso = nil")
run(g, 12)
check(len(g.beats()) >= 2 and not any("inv" in b or "meso" in b for b in g.beats()) and not any("error" in str(m) for m in g.logs()), "no meso / bag function: the reports go on without them")
raise SystemExit(0 if ns["ok_all"] else 1)
