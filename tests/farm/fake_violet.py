"""A fake Violet for the Lua runs (run_*_lua.py): loads the real controller script, steps its on_tick and answers its HTTP posts.
Not a test by itself. The fake still has core.trade, only so that run_removed_lua.py can show the script never calls it."""
import json, os
from lupa.lua51 import LuaRuntime
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = open(os.path.join(ROOT, "lua", "farm_controller.lua"), encoding="utf-8").read().replace("local PC_ID         = 0", "local PC_ID         = 1", 1).replace("PASTE_PROXYCHECK_TOKEN", "tok")
IDLE = {"action": "idle", "reason": "hold"}
LEVEL = {"action": "level", "needCreate": False, "class": "Hero", "profile": "Hero", "charName": "Kim", "target": 15}
ok_all = True

FAKE = r"""
function setup(src, role, mode)
  W = { clock = 0, stage = 2, bodies = {}, logs = {}, trade_open = false, calls = {}, allow = {}, terminated = false, mode = mode or "ok" }
  src = src:gsub('local ROLE          = "worker"', 'local ROLE          = "' .. role .. '"', 1)
  local core = { stage = { LOGO = 0, LOGIN = 1, FIELD = 2, CASH_SHOP = 3, AUCTION_HOUSE = 4, INTER_STAGE = 5, LOADING = 6, GATEWAY = 7, UNKNOWN = 8 } }
  function core.get_update_time() return W.clock end
  function core.log(m) W.logs[#W.logs + 1] = m end
  function core.log_error(m) W.logs[#W.logs + 1] = "ERR " .. m end
  function core.terminate() W.terminated = true end
  function core.logout() end
  core.http = { post = function(url, body, ct, h, cb) W.cb = cb; W.bodies[#W.bodies + 1] = body end }
  core.login = { get_step = function() return 2 end, get_accounts = function() return {} end, get_empty_slot_count = function() return 3 end,
                 get_switch_status = function() return nil end, switch_character = function() return true end }
  core.autochar = { get_classes = function() return {"Hero"} end, get_status = function() return {request="none"} end, create = function() return true end, cancel = function() end }
  core.profiles = { list = function() return { { id = 1, name = "Hero" } } end, get_active = function() return { id = 1, name = "Hero" } end, switch = function() return true end }
  core.object_manager = {
    get_local_player = function() return { is_valid = function() return true end, get_name = function() return "Kim" end, get_level = function() return 7 end } end,
    get_current_map = function() return { is_valid = function() return true end, get_id = function() return 100 end } end }
  core.game_profiles = { get_current = function() return { id = 100, name = "user0@mail.com" } end, list = function() return {} end, proxies = function() return {} end, get = function() return nil end }
  function core.get_channel_id() return 38 end
  function core.is_evading() return false end
  function core.change_channel() return true end
  function core.get_active_sessions() return {} end
  core.rusher = { rush = function() end, stop = function() end, is_rushing = function() return false end, get_status = function() return { rushing = false, action = "idle", elapsed = 0 } end }
  local function rec(name, ...) W.calls[#W.calls + 1] = { name = name, args = { ... }, t = W.clock } end
  core.trade = {
    is_open = function() return W.trade_open end,
    request = function(t) rec("request", t); if W.mode == "never_opens" then return true end; W.open_at = W.clock + 3000; return true end,
    accept = function() rec("accept"); return true end,
    cancel = function() rec("cancel"); W.trade_open = false; return true end,
    allowlist = { clear = function() rec("clear"); W.allow = {}; return true end, add = function(n) rec("add", n); W.allow[#W.allow + 1] = n; return true end },
  }
  if W.mode ~= "missing" then
    core.trade.put_item = function(...)
      rec("put_item", ...)
      if W.mode == "raises" then error("put_item: GMS only") end
      return false, "not supported on this game"
    end
    core.trade.put_meso = function(...) rec("put_meso", ...); return false, "not supported on this game" end
  end
  _G.core = core
  loadstring(src, "ctl")()
end
function step(ms, answer)
  W.clock = W.clock + ms
  if W.open_at and W.clock >= W.open_at then W.trade_open, W.open_at = true, nil end
  on_tick(W.stage)
  local cb = W.cb
  W.cb = nil
  if cb then cb({ status = 200, body = answer }) end
end
"""


def check(c, m):
    global ok_all
    print(("PASS " if c else "FAIL ") + m)
    ok_all = ok_all and bool(c)


class Game:
    def __init__(self, role="worker", mode="ok", cmd=None):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua.execute(FAKE)
        self.lua.globals().setup(SRC, role, mode)
        self.W = self.lua.globals().W
        self.cmd = cmd if cmd is not None else IDLE
        self.allow = None

    def run(self, seconds, tick_ms=100):
        body = {"cmd": self.cmd, "ops": []}
        if self.allow is not None:
            body["allow"] = self.allow
        ans = json.dumps(body)
        for _ in range(int(seconds * 1000 / tick_ms)):
            self.lua.globals().step(tick_ms, ans)

    def calls(self, name=None):
        out = [{"name": c["name"], "args": [c["args"][i] for i in sorted(c["args"].keys())] if c["args"] else [], "t": c["t"]} for c in self.W.calls.values()]
        return [c for c in out if name is None or c["name"] == name]

    def bodies(self):
        return [json.loads(b) for b in self.W.bodies.values()]

    def beats(self):
        return [b for b in self.bodies() if b.get("event") == "heartbeat"]

    def logs(self):
        return list(self.W.logs.values())
