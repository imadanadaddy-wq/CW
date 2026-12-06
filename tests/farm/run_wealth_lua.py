"""보유 현황 in the real controller script against a fake Violet: meso with every report in the field, the bag added up by item id
when it changed or the server asks. Needs `pip install lupa`. Run: python tests/farm/run_wealth_lua.py"""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
ns = {"__name__": "helper", "__file__": os.path.join(HERE, "run_tradetest_lua.py")}
exec(open(os.path.join(HERE, "run_tradetest_lua.py"), encoding="utf-8").read().split("# ---- 1. the normal run")[0], ns)
Game, check = ns["Game"], ns["check"]
IDLE = {"action": "idle", "reason": "hold"}
WORLD = r"""
W.meso = 146937
W.bag = { { id = 2040002, position = 28, count = 7, tab_id = 2, name = "Hat Accuracy Scroll: Greater" }, { id = 2044701, position = 19, count = 2, tab_id = 2, name = "Claw Attack Scroll: Intermediate" },
          { id = 2040002, position = 3, count = 5, tab_id = 2, name = "Hat Accuracy Scroll: Greater" }, { id = 1302000, position = 1, count = 0, tab_id = 1, name = "Sword" } }
local player = { is_valid = function() return true end, get_name = function() return "Kim" end, get_level = function() return 7 end, get_meso = function() return W.meso end,
                 get_position = function() return { x = 1, y = 2 } end }
core.object_manager.get_local_player = function() return player end
core.inventory = { get_all_items = function() W.looks = (W.looks or 0) + 1; return W.bag end }
"""


def game(role="worker"):
    g = Game(role=role, cmd=IDLE)
    g.lua.execute(WORLD)
    return g


def run(g, seconds, want=False):
    ans = json.dumps({"cmd": IDLE, "ops": [], **({"wantInv": True} if want else {})})
    for _ in range(int(seconds * 10)):
        g.lua.globals().step(100, ans)


g = game()
run(g, 12)
beats = g.beats()
check(len(beats) >= 2 and all(b.get("meso") == 146937 for b in beats), "every heartbeat in the field carries the meso")
invs = [b["inv"] for b in beats if "inv" in b]
check(len(invs) == 1 and invs[0] == [{"id": 1302000, "n": 1, "nm": "Sword"}, {"id": 2040002, "n": 12, "nm": "Hat Accuracy Scroll: Greater"}, {"id": 2044701, "n": 2, "nm": "Claw Attack Scroll: Intermediate"}],
      f"the bag is sent once, added up by item id (slots do not matter) ({invs[:1]})")
run(g, 130)
check(len([b for b in g.beats() if "inv" in b]) == 1 and g.W.looks <= 4, "an unchanged bag is not sent again, and it is looked at about once a minute")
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

g = game(role="tower")
run(g, 12)
beats = g.beats()
check(all(b.get("role") == "tower" for b in beats) and beats[-1].get("meso") == 146937 and any("inv" in b for b in beats), "the tower reports its meso and its bag too")

g = game()
g.lua.execute("core.inventory.get_all_items = function() error('boom') end; core.object_manager.get_local_player().get_meso = nil")
run(g, 12)
check(len(g.beats()) >= 2 and not any("inv" in b or "meso" in b for b in g.beats()) and not any("error" in str(m) for m in g.logs()), "no meso / bag function: the reports go on without them")
raise SystemExit(0 if ns["ok_all"] else 1)
