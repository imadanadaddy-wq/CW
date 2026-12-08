"""Fleet-mode controller test: real lua/farm_controller.lua (PC_ID=1) + real fleet.py in-process + a small fake Violet.
Needs `pip install lupa`. Run: python tests/farm/run_fleet_lua.py"""
import json, os, sys
from lupa.lua51 import LuaRuntime
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
from farm import FarmStore
from fleet import Fleet, windows, DAY
import fleet as _fleet; _fleet.LAUNCH_VIA_WEB = False      # this test drives the tower's own launch ops

src = open(os.path.join(ROOT, "lua", "farm_controller.lua"), encoding="utf-8").read().replace("local PC_ID         = 0", "local PC_ID         = 1", 1)
T = [1_700_000_000_000]
farm = FarmStore(None, clock=lambda: T[0]); fl = Fleet(farm)
fl.set_pc({"pc": 1, "sessions": 1})
fl.import_roster({"accounts": [{"id": f"user{i}@mail.com", "proxy": f"10.0.0.{i}:80"} for i in range(3)]})

# jump to a moment where account 1 (not the running client's account 0) is scheduled
slot = fl.f["slots"]["1-1"]
start = next(s for i, s, e in sorted(windows(fl._slot_seed("1-1"), slot["offset"], T[0], T[0] + 2 * DAY), key=lambda w: w[1]) if i == 1 and s > T[0])
T[0] = start + 120_000

def py_post(url, body, auth):
    assert auth == "Bearer tok", auth
    data = json.loads(body)
    if url.endswith("/api/fleet/hello"): return 200, json.dumps(fl.hello(data))
    if url.endswith("/api/fleet/report"): return 200, json.dumps(fl.report(data))
    return 404, "{}"

lua = LuaRuntime(unpack_returned_tuples=True)
lua.execute("""
function setup(src, post, T_get)
  W = { clock = 0, logs = {}, launches = {}, updates = {}, pending = {}, running = {}, proxy_of = {}, terminated = false }
  local stage = { LOGIN = 1, FIELD = 2 }
  local profs = { {id=100,name="user0@mail.com"}, {id=101,name="user1@mail.com"}, {id=102,name="user2@mail.com"} }
  local core = { stage = stage }
  function core.get_update_time() return W.clock end
  function core.log(m) W.logs[#W.logs+1] = m end
  function core.log_error(m) W.logs[#W.logs+1] = "ERR " .. m end
  function core.terminate() W.terminated = true end
  function core.logout() end
  core.http = { post = function(url, body, ct, headers, cb) W.q = { url=url, body=body, headers=headers, cb=cb } end }
  core.login = { get_step = function() return 2 end, get_accounts = function() return {} end }
  core.autochar = { get_classes = function() return {"Hero","Bishop"} end, get_status = function() return {request="none"} end, create = function() return true end, cancel = function() end }
  core.profiles = { list = function() return {{id=1,name="Hero"}} end, get_active = function() return nil end, switch = function() return true end }
  core.object_manager = { get_local_player = function() return nil end }
  core.game_profiles = {
    get_current = function() return { id = 100, name = "user0@mail.com" } end,
    list = function() local o = {} for _, p in ipairs(profs) do o[#o+1] = { id=p.id, name=p.name, running = (p.id == 100) or W.running[p.id] or false, proxy_id = W.proxy_of[p.id] } end return o end,
    proxies = function() return { { id = 9, name = "px", ip = "10.0.0.1", port = 80 } } end,
    get = function(id) for _, p in ipairs(profs) do if p.id == id then return { id=id, running = (id == 100) or W.running[id] or false, proxy_id = W.proxy_of[id] } end end end,
    update = function(id, ch) W.updates[#W.updates+1] = { id=id, proxy=ch.proxy_id }; W.pending[#W.pending+1] = { rid = 500 + #W.updates, kind = "update", id = id, ch = ch }; return 500 + #W.updates end,
    launch = function(id) W.launches[#W.launches+1] = id; W.pending[#W.pending+1] = { rid = 900 + #W.launches, kind = "launch", id = id }; return 900 + #W.launches end,
  }
  local env = setmetatable({ core = core }, { __index = _G })
  local f = assert(loadstring(src, "farm_controller")); setfenv(f, env); f(); W.env = env
end
function step(post)
  W.clock = W.clock + 600
  if W.q then local q = W.q; W.q = nil; local status, body = post(q.url, q.body, q.headers["Authorization"]); q.cb({ status = status, body = body }) end
  W.env.on_tick(1)
  local p = table.remove(W.pending, 1)
  if p then
    if p.kind == "update" then W.proxy_of[p.id] = p.ch.proxy_id elseif not W.fail_msg then W.running[p.id] = true end
    if p.kind == "launch" and W.fail_msg then W.running[p.id] = nil; W.env.on_game_profile_result(p.rid, { ok = false, error = "failed", message = W.fail_msg })
    else W.env.on_game_profile_result(p.rid, { ok = true }) end
  end
end
""")
src = src.replace("PASTE_PROXYCHECK_TOKEN", "tok")
lua.eval("setup")(src, py_post, None)
W = lua.eval("W")
# the controller needs the proxy list to include the roster proxy of account 1: 10.0.0.1:80 -> Violet proxy id 9
step = lua.eval("step")
for _ in range(120):
    T[0] += 600
    step(py_post)
fails = []
def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: fails.append(m)
check(list(W.launches.values()) == [101], f"launched exactly the scheduled profile 101 (got {list(W.launches.values())})")
check([ (u.id, u.proxy) for u in W.updates.values() ] == [(101, 9)], "proxy of profile 101 set to Violet proxy 9 before the launch")
check(not W.terminated, "keeper client was not closed while the scheduled client was not yet alive")
errs = [l for l in W.logs.values() if str(l).startswith("ERR")]
check(not errs, f"no controller errors {errs[:3]}")
# now profile 101 is 'alive': report as that account, then the keeper must be told to finish
fl.report({"pc": 1, "event": "heartbeat", "account": "101", "stage": "FIELD"})
for _ in range(40):
    T[0] += 600
    step(py_post)
check(W.terminated, "keeper terminated itself once the scheduled client was alive")

# ---- second scenario: Violet refuses the launch and sends a text -> the server keeps it for the group detail
fl.f["issued"].clear()
for a in farm.s["accounts"].values(): a["lastSeen"] = None
lua.eval("setup")(src, py_post, None)
W = lua.eval("W"); W["fail_msg"] = "Game account blocked (reason 1) test text"
step = lua.eval("step")
for _ in range(60):
    T[0] += 600
    step(py_post)
msg = (fl.f["roster"]["user1@mail.com"].get("launchMsg") or {})
check(msg.get("error") == "failed" and "blocked (reason 1)" in msg.get("msg", ""), f"launch refusal text reached the server (got {msg})")
check(any("blocked (reason 1)" in str(e.get("msg", "")) for e in farm.s["events"]), "the text is also in the event log")
sys.exit(1 if fails else 0)
