"""드롭 이전 (`dropxfer`) in the real controller script against a fake Violet: the worker walks to the tower's spot, drops the named
items (core.inventory.change_slot_position to slot 0) until none is left, and never drops while a character that is not ours is on
the map. The tower picks up when the server's reply says so. Needs `pip install lupa`. Run: python tests/farm/run_dropxfer_lua.py"""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
ns = {"__name__": "helper", "__file__": os.path.join(HERE, "run_tradetest_lua.py")}
exec(open(os.path.join(HERE, "run_tradetest_lua.py"), encoding="utf-8").read().split("# ---- 1. the normal run")[0], ns)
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

# 6. meso: through the game's own windows (core.game_ui), 10,000 at a time, never typed into a window that was already there (the chat bar)
UI = r"""
W.meso, W.inv_open, W.prompt, W.chat_typed, W.meso_drops, W.keyp = 34000, false, nil, {}, {}, {}
core.object_manager.get_local_player().get_meso = function() return W.meso end
local HN = 1000
local function ctl(t) HN = HN + 1; t.handle = HN; t.get_handle = function() return t.handle end; t.is_valid = function() return true end; t.get_type = function() return t.type end; t.get_id = function() return t.id end
  t.get_position = function() return t.pos end; t.get_text = function() return t.text end; t.is_read_only = function() return false end; return t end
local function win(t)
  t.get_handle = function() return t.handle end; t.get_kind = function() return t.kind end; t.get_ui_type = function() return t.ui end
  t.get_resource_path = function() return t.res end; t.get_size = function() return t.size end; t.get_position = function() return t.pos end
  t.find_controls = function(_, f) local out = {} for _, c in ipairs(t.controls) do if not f or not f.type or f.type == c.type then out[#out + 1] = c end end return out end
  t.find_control = function(self, f) return self:find_controls(f)[1] end
  t.click_at = function(_, x, y) W.click_at = { x, y } end
  return t
end
local chat_edit = ctl({ type = "edit", id = 1, pos = { x = 10, y = 580 }, text = "" })
chat_edit.set_text = function(_, v) W.chat_typed[#W.chat_typed + 1] = v end
chat_edit.press_key = function() W.chat_typed[#W.chat_typed + 1] = "ENTER" end
local chat = win({ handle = 1, kind = "ui_window", ui = 3, res = "UI/StatusBar.img/chat", size = { width = 500, height = 40 }, pos = { x = 0, y = 560 }, controls = { chat_edit } })
local coin = ctl({ type = "button", id = 7, pos = { x = 305, y = 455 } })
coin.click = function()
  local e = ctl({ type = "edit", id = 1, pos = { x = 0, y = 0 }, text = "50" })     -- (a default amount is already in the box)
  local function confirm()
    local n = tonumber(e.text)
    if not W.refuse_meso then W.meso = W.meso - n end
    W.meso_drops[#W.meso_drops + 1] = { n = n, players = #W.players }; W.prompt = nil
  end
  e.set_text = function(_, v) W.set_text_used = true; if W.mode_ui ~= "nothing_types" then e.text = v end end
  e.press_key = function(_, k)
    W.ctl_keys = (W.ctl_keys or 0) + 1
    if W.mode_ui == "set_only" or W.mode_ui == "nothing_types" then return end
    if k == 0x08 then e.text = string.sub(e.text, 1, -2) elseif k >= 0x30 and k <= 0x39 then e.text = e.text .. string.char(k) elseif k == 0x0D then confirm() end
  end
  local okb = ctl({ type = "button", id = 1, pos = { x = 150, y = 80 }, text = "OK" })
  okb.click = confirm
  local cancel = ctl({ type = "button", id = 2, pos = { x = 200, y = 80 }, text = "CANCEL" })
  cancel.click = function() W.cancelled = (W.cancelled or 0) + 1; W.prompt = nil end
  W.prompt = win({ handle = 100 + #W.meso_drops, kind = "ui_window", ui = -1, size = { width = 209, height = 114 }, pos = { x = 832, y = 540 }, controls = { e, okb, cancel } })
  e.get_window = function() return W.prompt end
end
local close = ctl({ type = "button", id = 2, pos = { x = 470, y = 205 } })
close.click = function() W.wrong_click = true end
local inv = win({ handle = 2, kind = "ui_window", ui = 12, res = "UI/UIWindow.img/Item", size = { width = 185, height = 270 }, pos = { x = 300, y = 200 }, controls = { close, coin } })
inv.is_valid = function() return W.inv_open end
coin.is_valid = function() return true end
core.game_ui = { get_windows = function() local out = { chat } if W.inv_open then out[#out + 1] = inv end if W.prompt then out[#out + 1] = W.prompt end return out end,
  find_window = function(f) W.finds = (W.finds or 0) + 1
    if W.inv_open and f.kind == "ui_window" and f.resource == "Item" then return inv end return nil end,
  get_focused_control = function() if W.prompt then return W.prompt.controls[1] end if W.chat_focus then return chat_edit end return nil end }
core.input.press_key = function(k)
  if k == 0x49 then W.keyp[#W.keyp + 1] = k; W.inv_open = not W.inv_open; return end
  W.chat_typed[#W.chat_typed + 1] = k                    -- any other key tap would go to whatever has the keyboard
end
"""
MESO = dict(CMD, meso=True, unit=10000, keep=0)
g = game(cmd=MESO)
g.lua.execute(UI)
g.run(11)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check(len(g.W.meso_drops) == 0 and x.get("step") == "type_ctl", f"meso: the steps not seen working yet are announced before they run (after 11 s at '{x.get('step')}')")
check(any("next step = type_ctl" in str(m) for m in g.logs()), "meso: such a step is named in the console before it is carried out")
g.run(40)
md = [dict(d) for d in g.W.meso_drops.values()]
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check(len(dropped(g)) == 2 and [d["n"] for d in md] == [10000, 10000, 10000, 4000], f"meso: after the items, 10,000 at a time and the rest last ({[d['n'] for d in md]})")
check(list(g.W.keyp.values()) == [0x49], "meso: key I opens the item inventory once")
check(not g.W.set_text_used and g.W.ctl_keys > 0, "meso: the amount goes into the box itself (control:press_key), no key tap to the game window")
check(not list(g.W.chat_typed.values()) and not g.W.wrong_click, "meso: nothing is typed into the chat box, no other button is clicked")
check((x["st"], x["meso"], x["n"]) == ("done", 34000, 150), f"meso: reports done with what left the purse ({x['st']}, {x.get('meso')})")

g = game(cmd=dict(MESO, items=[], keep=5000))
g.lua.execute(UI)
g.run(40)
check([dict(d)["n"] for d in g.W.meso_drops.values()] == [10000, 10000, 9000] and g.W.meso == 5000, "meso only, with an amount to keep: stops at it")

g = game(cmd=dict(MESO, items=[]))
g.lua.execute(UI)
g.run(19)
n = len(g.W.meso_drops)
g.lua.execute('W.players[#W.players + 1] = { id = 9, name = "Stranger", position = { x = 0, y = 0 } }')
g.run(15)
check(0 < n < 4 and len(g.W.meso_drops) == n, "meso: someone walks in: no further drop")

g = game(cmd=dict(MESO, items=[]))
g.lua.execute(UI)
g.lua.execute("W.refuse_meso = true")
g.run(120)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check((x["st"], x["why"]) == ("failed", "meso_refused") and "UIWindow.img/Item" in (x.get("dump") or ""), "meso: the purse does not shrink: gives up and sends what the windows look like")

g = game(cmd=dict(MESO, items=[]))
g.lua.execute(UI)
g.lua.execute("core.input.press_key = function(k) W.keyp[#W.keyp + 1] = k end")     # the inventory never opens
g.run(90)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check((x["st"], x["why"]) == ("failed", "no_inventory") and not list(g.W.chat_typed.values()), "meso: no item inventory window: fails, the chat box is left alone")

g = game(cmd=dict(MESO, items=[]))
g.lua.execute(UI)
g.lua.execute('W.mode_ui = "set_only"')
g.run(60)
check(g.W.meso == 0 and g.W.set_text_used, "meso: keys do not reach the box, set_text does: that way is used (and kept)")

g = game(cmd=dict(MESO, items=[]))
g.lua.execute(UI)
g.lua.execute('W.mode_ui = "nothing_types"')
g.run(60)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check((x["st"], x["why"]) == ("failed", "meso_prompt") and g.W.cancelled == 1 and g.W.meso == 34000 and "wanted 10000" in x["dump"], "meso: the box takes neither: CANCEL is clicked, nothing is dropped, the reason is shown")

g = game(cmd=dict(MESO, items=[]))
g.lua.execute(UI)
g.lua.execute("W.chat_focus = true")
g.lua.execute("local gw = core.game_ui.find_window; core.game_ui.find_window = function(f) local w = gw(f); if w then w.find_controls = function() return {} end; w.click_at = function() end end; return w end")
g.run(60)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check((x["st"], x["why"]) == ("failed", "no_meso_prompt") and not list(g.W.chat_typed.values()), "meso: the amount box does not open while the chat box has the keyboard: nothing is typed into the chat")
raise SystemExit(0 if ns["ok_all"] else 1)
