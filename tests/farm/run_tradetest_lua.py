"""거래창 시험 (`tradetest`) and the tower's trade allowlist in the real controller script against a fake Violet.
The test never completes a trade: the worker asks the tower for a trade, tries put_item / put_meso once, reports what the API answered and cancels.
Needs `pip install lupa`. Run: python tests/farm/run_tradetest_lua.py"""
import json, os
from lupa.lua51 import LuaRuntime
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = open(os.path.join(ROOT, "lua", "farm_controller.lua"), encoding="utf-8").read().replace("local PC_ID         = 0", "local PC_ID         = 1", 1).replace("PASTE_PROXYCHECK_TOKEN", "tok")
TT = {"action": "tradetest", "target": "TowerChar", "tab": 4, "pos": 3, "count": 2, "meso": 1, "id": 111}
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
        self.cmd = cmd if cmd is not None else TT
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


# ---- 1. the normal run: request once, window opens, put_item + put_meso once, cancel once, nothing accepted
g = Game()
g.run(1)
rq = g.calls("request")
check(len(rq) == 1 and rq[0]["args"] == ["TowerChar"], "asks the tower for a trade once (core.trade.request(target))")
check(not g.calls("put_item"), "nothing is put into the window before it is open")
g.run(10)
pi, pm = g.calls("put_item"), g.calls("put_meso")
check(len(pi) == 1 and pi[0]["args"] == [4, 3, 2] and len(pm) == 1 and pm[0]["args"] == [1], "once the window is open: put_item(tab, pos, count) and put_meso(meso), once each")
check(len(g.calls("cancel")) == 1 and not g.W.trade_open, "the trade is cancelled at the end, once")
check(not g.calls("accept"), "the worker never accepts a trade")
g.run(30)
check(len(g.calls("request")) == 1 and len(g.calls("put_item")) == 1 and len(g.calls("cancel")) == 1, "after the end nothing more is called")
last = g.beats()[-1]["tradetest"]
check(last["id"] == 111 and last["st"] == "done" and last["res"]["item"]["ok"] is False and last["res"]["item"]["err"] == "not supported on this game", "heartbeat reports the step and the API's answer (false + text)")
check(last["res"]["request"]["ok"] is True and last["res"]["cancel"]["ok"] is True, "request and cancel results are reported too")
check(any(b["tradetest"]["st"] == "open" for b in g.beats() if "tradetest" in b) or any(b["tradetest"]["st"] == "check" for b in g.beats() if "tradetest" in b), "the steps are reported while it runs")

# ---- 2. the function is missing on this client / raises
g = Game(mode="missing")
g.run(15)
last = g.beats()[-1]["tradetest"]
check(last["st"] == "done" and last["res"]["item"].get("missing") is True and last["res"]["meso"].get("missing") is True and len(g.calls("cancel")) == 1, "put_item / put_meso missing: reported as missing, trade still cancelled")
g = Game(mode="raises")
g.run(15)
last = g.beats()[-1]["tradetest"]
check(last["st"] == "done" and last["res"]["item"].get("raised") is True and "GMS only" in last["res"]["item"]["err"] and not g.W.terminated, "a Lua error inside put_item is caught and reported, the script goes on")

# ---- 3. the trade never opens: three asks, 8 s apart, then failed
g = Game(mode="never_opens")
g.run(60)
rq = g.calls("request")
last = g.beats()[-1]["tradetest"]
check(len(rq) == 3 and rq[1]["t"] - rq[0]["t"] >= 8000 and not g.calls("put_item"), "trade does not open: 3 requests at least 8 s apart, no put_item")
check(last["st"] == "failed" and last["res"]["reason"]["err"] == "trade_not_opened", "then it reports failed: trade_not_opened")

# ---- 4. meso 0 skips put_meso; a changed command cancels an open trade
g = Game(cmd={**TT, "meso": 0})
g.run(15)
check(len(g.calls("put_item")) == 1 and not g.calls("put_meso"), "meso 0: put_meso is not tried")
g = Game()
g.run(4)
g.W.trade_open = True
g.cmd = LEVEL
g.run(3)
check(len(g.calls("cancel")) >= 1 and not g.W.trade_open, "the server takes the command back while a trade is open: the trade is cancelled")
n = len(g.beats())
g.run(12)
after = g.beats()[n:]
check(len(after) >= 2 and not any("tradetest" in b for b in after), "no tradetest field once the command is gone")

# ---- 5. the tower: allowlist from the server, only those names, changes applied once
g = Game("tower", cmd=LEVEL)
g.allow = ["Kim", "Kim", ""]
g.run(10)
check(list(g.W.allow.values()) == ["Kim"] and [c["name"] for c in g.calls()][:1] == ["clear"], "tower: the allowlist is cleared, then holds the (non-empty) names the server sent")
n_before = len(g.calls())
g.run(10)
check(len(g.calls()) == n_before, "same list again: allowlist is not rewritten")
g.allow = []
g.run(8)
check(len(g.W.allow) == 0, "empty list from the server: the allowlist is cleared")
check(not g.calls("accept") and not g.calls("request") and not g.calls("put_item") and not g.W.terminated, "the tower never requests, accepts or puts anything")
g = Game(cmd=LEVEL)
g.allow = ["Kim"]
g.run(8)
check(not g.calls("add") and not g.calls("clear"), "a worker ignores an allow list (only ROLE=tower has one)")
g = Game("tower", cmd=TT)
g.run(15)
check(not g.calls("request") and not g.calls("put_item"), "ROLE=tower: a tradetest command does nothing")

# ---- nothing secret in the log
g = Game()
g.run(30)
text = "\n".join(g.logs())
check("tok" not in text and "ERR" not in text and "tradetest: trade request to TowerChar (try 1)" in text, "controller log: the request line, no error, no token")
raise SystemExit(0 if ok_all else 1)
