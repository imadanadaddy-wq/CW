"""ROLE = "tower" never closes the game, whatever the server says; ROLE = "worker" still does. Needs `pip install lupa`.
Run: python tests/farm/run_tower_role_lua.py"""
import json, os
from lupa.lua51 import LuaRuntime
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = open(os.path.join(ROOT, "lua", "farm_controller.lua"), encoding="utf-8").read().replace("local PC_ID         = 0", "local PC_ID         = 1", 1).replace("PASTE_PROXYCHECK_TOKEN", "tok")
FINISH = json.dumps({"cmd": {"action": "finish", "mode": "terminate", "reason": "not_seated"}, "ops": []})
ok_all = True

def run(role):
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute("""
    function setup(src, role)
      W = { clock = 0, terminated = false, logouts = 0 }
      src = src:gsub('local ROLE          = "worker"', 'local ROLE          = "' .. role .. '"', 1)
      local core = { stage = { LOGIN = 1, FIELD = 2 } }
      function core.get_update_time() return W.clock end
      function core.log() end
      function core.log_error() end
      function core.terminate() W.terminated = true end
      function core.logout() W.logouts = W.logouts + 1 end
      core.http = { post = function(url, body, ct, h, cb) W.cb = cb end }
      core.login = { get_step = function() return 2 end, get_accounts = function() return {} end, get_empty_slot_count = function() return 3 end,
                     get_switch_status = function() return nil end, switch_character = function() return true end }
      core.autochar = { get_classes = function() return {"Hero"} end, get_status = function() return {request="none"} end, create = function() return true end, cancel = function() end }
      core.profiles = { list = function() return {} end, get_active = function() return nil end, switch = function() return true end }
      core.object_manager = { get_local_player = function() return nil end }
      core.game_profiles = { get_current = function() return { id = 100, name = "tower" } end, list = function() return {} end, proxies = function() return {} end, get = function() return nil end }
      _G.core = core
      loadstring(src, "ctl")()
    end
    function tick(stage) on_tick(stage) end
    function answer(body) local cb = W.cb; W.cb = nil; if cb then cb({ status = 200, body = body }) end end
    function terminated() return W.terminated end
    """)
    lua.globals().setup(SRC, role)
    for i in range(6):
        lua.execute(f"W.clock = {i * 12000}")
        lua.globals().tick(1)
        lua.globals().answer(FINISH)
    return bool(lua.globals().terminated())

for role, want in (("tower", False), ("worker", True)):
    got = run(role)
    print(("PASS" if got == want else "FAIL"), f"ROLE={role}: game {'closed' if got else 'kept running'} after a finish command")
    ok_all &= got == want
raise SystemExit(0 if ok_all else 1)
