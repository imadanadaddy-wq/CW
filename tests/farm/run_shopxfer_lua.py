"""메소 이전 (`shopxfer`) in the real controller script against a fake Violet: the worker enters the tower's FM shop and buys the
dearest row it can pay without going below `keep`, one bundle at a time, until nothing fits. Needs lupa. Run: python tests/farm/run_shopxfer_lua.py"""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
ns = {"__name__": "helper", "__file__": os.path.join(HERE, "fake_violet.py")}
exec(open(os.path.join(HERE, "fake_violet.py"), encoding="utf-8").read(), ns)
Game, check = ns["Game"], ns["check"]
CMD = {"action": "shopxfer", "id": 77, "target": "TowerChar", "ch": 38, "map": 100, "keep": 100000}
SHOP = r"""
W.meso, W.open, W.buys, W.enters = %d, false, {}, 0
W.rows = { { slot = 0, item_id = 2000000, bundles = 5, per_bundle = 1, price = 1000000 }, { slot = 1, item_id = 2000001, bundles = 9, per_bundle = 1, price = 300000 },
           { slot = 2, item_id = 2000002, bundles = 0, per_bundle = 1, price = 10 } }
local player = { is_valid = function() return true end, get_name = function() return "Kim" end, get_level = function() return 22 end,
                 get_meso = function() return W.meso end, get_position = function() return { x = 1, y = 2 } end }
core.object_manager.get_local_player = function() return player end
core.player_shop = {
  get_shops = function() return %s end,
  enter = function(id) W.enters = W.enters + 1; W.open = true; return true end,
  is_open = function() return W.open end,
  get_info = function() return W.open and { kind = "personal", owner = "towerchar", title = "x" } or nil end,
  get_items = function() return W.open and W.rows or nil end,
  buy = function(slot, n)
    W.buys[#W.buys + 1] = slot
    for _, r in ipairs(W.rows) do if r.slot == slot then
      if W.meso < r.price then return false, "not_enough_mesos" end
      r.bundles = r.bundles - n; W.meso = W.meso - r.price
    end end
    return true
  end,
  close = function() W.open = false; return true end,
}
"""
SHOPS = '{ { id = 5, kind = "personal", owner = "Other" }, { id = 9, kind = "personal", owner = "TowerChar" } }'


def game(meso=2_600_000, shops=SHOPS, cmd=CMD):
    g = Game(cmd=cmd)
    g.lua.execute(SHOP % (meso, shops))
    return g


g = game()
g.run(40)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
buys = list(g.W.buys.values())
check(buys == [0, 0, 1], f"buys the dearest row it can pay, then the cheaper one, never below keep ({buys})")
check((x["st"], x["n"], g.W.meso) == ("done", 2_300_000, 300_000) and not g.W.open, f"done: 2.3M went to the tower; 300,000 left (nothing more fits above keep 100,000), shop closed ({x}, {g.W.meso})")
check(g.W.enters == 1, "entered the tower's shop once (not the other shop)")

g = game(shops="{}")
g.run(25)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check((x["st"], x["why"]) == ("failed", "no_shop") and not list(g.W.buys.values()), "no shop of the tower: fails, nothing bought")

g = game(cmd=dict(CMD, map=999))
g.run(6)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check((x["st"], x["why"]) == ("wait", "not_same_map") and g.W.enters == 0, "not on the tower's map: waits")

g = game(meso=50_000)
g.run(10)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check(x["st"] == "done" and not list(g.W.buys.values()), "less than keep: nothing to buy, done")

g = game()
g.lua.execute("core.player_shop.buy = function(slot) W.buys[#W.buys + 1] = slot; return true end")    # the buy never goes through
g.run(30)
x = [b["xfer"] for b in g.beats() if "xfer" in b][-1]
check(x["st"] == "failed" and x["why"].startswith("buy_refused") and len(g.W.buys) <= 5, f"meso never drops: gives up after a few tries ({x['why']}, {len(g.W.buys)})")
raise SystemExit(0 if ns["ok_all"] else 1)
