"""드롭 이전 (`dropxfer`) in the real controller script against a fake Violet: the worker walks to the tower's spot, drops the named
items (core.inventory.change_slot_position to slot 0) until none is left, and never drops while a character that is not ours is on
the map. The tower picks up when the server's reply says so. Needs `pip install lupa`. Run: python tests/farm/run_dropxfer_lua.py"""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
ns = {"__name__": "helper", "__file__": os.path.join(HERE, "fake_violet.py")}
exec(open(os.path.join(HERE, "fake_violet.py"), encoding="utf-8").read(), ns)
Game, check = ns["Game"], ns["check"]
CMD = {"action": "dropxfer", "id": 7, "items": [4000000, 4000016], "x": 500, "y": 100, "ch": 38, "map": 100, "allow": ["TowerChar", "kim", "Mate"]}

WORLD = r"""
W.px, W.py, W.players, W.moves, W.dropped, W.loots, W.drops = 300, 100, { { id = 1, name = "TowerChar", position = { x = 500, y = 100 } } }, {}, {}, 0, {}
W.bag = { { id = 4000000, position = 1, count = 120, tab_id = 4, is_protected = false }, { id = 2000000, position = 1, count = 50, tab_id = 2, is_protected = false },
          { id = 4000016, position = 5, count = 30, tab_id = 4, is_protected = false }, { id = 4000000, position = 9, count = 7, tab_id = 4, is_protected = true } }
local player = { is_valid = function() return true end, get_name = function() return "Kim" end, get_level = function() return 7 end,
                 get_position = function() return { x = W.px, y = W.py } end }
local map = { is_valid = function() return true end, get_id = function() return 100 end, get_players = function() return W.players end, get_drops = function() return W.drops end }
core.object_manager.get_local_player = function() return player end
core.object_manager.get_current_map = function() return map end
core.input = { move_x = function(x) W.moves[#W.moves + 1] = x; W.px = x end, loot = function() W.loots = W.loots + 1; return true end }
core.inventory = { get_all_items = function() return W.bag end,
  change_slot_position = function(tab, pos, new, count)
    W.dropped[#W.dropped + 1] = { tab = tab, pos = pos, new = new, count = count, players = #W.players }
    if W.refuse then return end
    for i, it in ipairs(W.bag) do if it.tab_id == tab and it.position == pos then table.remove(W.bag, i) break end end
  end }
"""


def game(role="worker", cmd=CMD):
    g = Game(role=role, cmd=cmd)
    g.lua.execute(WORLD)
    return g


def dropped(g):
    return [dict(d) for d in g.W.dropped.values()]


# 1. the normal run
g = game()
g.run(1.5)
check(not dropped(g), "nothing is dropped in the first two seconds (the map must stay clear first)")
g.run(12)
d = dropped(g)
check(list(g.W.moves.values()) == [500], "walks to the tower's x once (core.input.move_x)")
check([(x["tab"], x["pos"], x["new"], x["count"]) for x in d] == [(4, 1, 0, 120), (4, 5, 0, 30)], "drops every named, unprotected stack whole, to slot 0; other items and the protected stack stay")
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check((x["st"], x["n"], x["drops"]) == ("done", 150, 2), f"reports done with what left the bag ({x})")
g.run(10)
check(len(dropped(g)) == 2, "nothing more is dropped after it is done")

# 2. a stranger on the map: nothing is dropped; it goes on when the map is clear again; someone walking in stops it
g = game()
g.lua.execute('W.players[#W.players + 1] = { id = 9, name = "Stranger", position = { x = 0, y = 0 } }')
g.run(20)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check(not dropped(g) and x["st"] == "wait" and x["why"] == "stranger:Stranger", "a character that is not ours on the map: nothing is dropped, the reason is reported")
g.lua.execute("table.remove(W.players)")
g.run(2.6)
check(len(dropped(g)) == 1, "the map is clear again: dropping starts")
g.lua.execute('W.players[#W.players + 1] = { id = 9, name = "Stranger", position = { x = 0, y = 0 } }')
g.run(10)
check(len(dropped(g)) == 1 and all(x["players"] == 1 for x in dropped(g)), "someone walks in during the transfer: no further drop")

# 3. our own characters (any case) do not stop it; an unreadable player list does
g = game()
g.lua.execute('W.players[#W.players + 1] = { id = 3, name = "MATE", position = { x = 0, y = 0 } }')
g.run(12)
check(len(dropped(g)) == 2, "our own characters on the map (names compared without case) do not stop it")
g = game()
g.lua.execute("core.object_manager.get_current_map().get_players = function() error('x') end")
g.run(12)
check(not dropped(g), "the player list cannot be read: nothing is dropped")

# 4. another level, another map, a refused drop
g = game()
g.lua.execute("W.py = 400")
g.run(12)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check(not dropped(g) and (x["st"], x["why"]) == ("failed", "not_same_level"), "the tower stands on another level: fails without dropping")
g = game(cmd=dict(CMD, map=999))
g.run(12)
check(not dropped(g), "not on the tower's map: nothing is dropped")
g = game()
g.lua.execute("W.refuse = true")
g.run(20)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check((x["st"], x["why"]) == ("failed", "drop_refused") and len(dropped(g)) == 6, "the game does not take the drop: gives up after 6 requests")

# 5. the tower: picks up only while the server's reply says loot, and never follows the dropxfer command
g = game(role="tower", cmd={"action": "idle"})
g.run(5)
check(g.W.loots == 0, "tower: no pick-up without the server's word")
g.allow = []
g.cmd = {"action": "idle"}
import json
orig = g.run


def run_loot(seconds, tick_ms=100):
    ans = json.dumps({"cmd": {"action": "idle"}, "ops": [], "allow": [], "loot": True})
    for _ in range(int(seconds * 1000 / tick_ms)):
        g.lua.globals().step(tick_ms, ans)


g.lua.execute("W.px = 500")
run_loot(8)
check(g.W.loots >= 3, f"tower: picks up while the reply says loot ({g.W.loots})")
g.lua.execute("W.drops = { { id = 4000000, unique_id = 1, position = { x = 560, y = 100 } } }")
n = len(g.W.moves)
run_loot(5)
check(list(g.W.moves.values())[n:] == [560], "tower: steps to a drop that lies a little off (at most 150 px)")
g.lua.execute("W.drops = { { id = 4000000, unique_id = 2, position = { x = 2000, y = 100 } } }")
n = len(g.W.moves)
run_loot(5)
check(len(g.W.moves) == n, "tower: does not walk to a drop far away")
g = game(role="tower", cmd=CMD)
g.run(12)
check(not dropped(g), "tower: a dropxfer command is not followed")

# 6. meso: there is no SDK function that drops it, and the game's own windows are not touched any more. A command that still asks
# for meso (an old server) drops the items and ends; nothing is typed, no window is opened.
g = game(cmd=dict(CMD, meso=True, unit=10000, keep=0))
g.lua.execute("""
W.ui_calls = 0
core.game_ui = setmetatable({}, { __index = function() return function() W.ui_calls = W.ui_calls + 1 end end })
core.input.press_key = function() W.ui_calls = W.ui_calls + 1 end
core.object_manager.get_local_player().get_meso = function() return 34000 end
""")
g.run(40)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check(x["st"] == "done" and x["n"] == 150 and len(dropped(g)) == 2, f"a command that asks for meso: the items are dropped and it ends ({x})")
check(g.W.ui_calls == 0 and set(x) == {"id", "st", "n", "drops"}, "no game window is opened or typed into, and the report has no meso fields")
g = game(cmd=dict(CMD, items=[], meso=True))
g.run(15)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check(x["st"] == "done" and not dropped(g), "meso only: nothing to do, ends at once")
raise SystemExit(0 if ns["ok_all"] else 1)
