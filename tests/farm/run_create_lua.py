"""Profile creation (option B): real lua/farm_controller.lua (PC_ID=1) + real fleet.py + secret store + a small fake Violet.
Needs `pip install lupa cryptography`. Run: python tests/farm/run_create_lua.py"""
import json, os, sys, tempfile
from lupa.lua51 import LuaRuntime
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
from farm import FarmStore
from fleet import Fleet
from secrets_store import SecretStore

src = open(os.path.join(ROOT, "lua", "farm_controller.lua"), encoding="utf-8").read().replace("local PC_ID         = 0", "local PC_ID         = 1", 1).replace("PASTE_PROXYCHECK_TOKEN", "tok")
T = [1_700_000_000_000]
farm = FarmStore(None, clock=lambda: T[0]); d = tempfile.mkdtemp()
fl = Fleet(farm, SecretStore(os.path.join(d, "s.enc"), "tok")); fl.set_pc({"pc": 1, "sessions": 1})
fl.secrets_import({"accounts": [{"id": f"new{i}", "pw": f"PW{i}"} for i in range(3)],
                   "proxies": [{"ip": "7.7.7.7", "port": "1080", "user": "pu", "pw": "pp"}]})
assert fl.group_action({"action": "create", "b1": 1})["ok"]
fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5", "settings": "classic BASE"})

def py_post(url, body, auth):
    assert auth == "Bearer tok", auth
    data = json.loads(body)
    if url.endswith("/api/fleet/hello"): return 200, json.dumps(fl.hello(data))
    if url.endswith("/api/fleet/report"): return 200, json.dumps(fl.report(data))
    return 404, "{}"

lua = LuaRuntime(unpack_returned_tuples=True)
lua.execute("""
function setup(src)
  W = { clock = 0, logs = {}, profs = { {id=100,name="tower"} }, proxies = {}, pending = {}, created = {}, cproxies = {}, updates = {}, nid = 200, terminated = false }
  local core = { stage = { LOGIN = 1, FIELD = 2 } }
  function core.get_update_time() return W.clock end
  function core.log(m) W.logs[#W.logs+1] = m end
  function core.log_error(m) W.logs[#W.logs+1] = "ERR " .. m end
  function core.terminate() W.terminated = true end
  function core.logout() end
  core.http = { post = function(url, body, ct, headers, cb) W.q = { url=url, body=body, headers=headers, cb=cb } end }
  core.login = { get_step = function() return 2 end, get_accounts = function() return {} end }
  core.autochar = { get_classes = function() return {"Hero"} end, get_status = function() return {request="none"} end, create = function() return true end, cancel = function() end }
  core.profiles = { list = function() return {{id=1,name="Hero"},{id=7,name="Classic base"}} end, get_active = function() return nil end, switch = function() return true end }
  core.object_manager = { get_local_player = function() return nil end }
  core.game_profiles = {
    get_current = function() return { id = 100, name = "tower" } end,
    list = function() local o = {} for _, p in ipairs(W.profs) do o[#o+1] = { id=p.id, name=p.name, running = p.id == 100, proxy_id = p.proxy_id } end return o end,
    proxies = function() return W.proxies end,
    get = function(id) for _, p in ipairs(W.profs) do if p.id == id then return { id = id, running = id == 100, proxy_id = p.proxy_id } end end return { id = id, running = id == 100 } end,
    update = function(id, ch) W.updates[#W.updates+1] = { id = id, proxy_id = ch.proxy_id }; W.nid = W.nid + 1; W.pending[#W.pending+1] = { rid = W.nid, kind = "update", id = id, proxy_id = ch.proxy_id }; return W.nid end,
    create_proxy = function(o) W.cproxies[#W.cproxies+1] = o; W.nid = W.nid + 1; W.pending[#W.pending+1] = { rid = W.nid, kind = "proxy", o = o }; return W.nid end,
    create = function(o) W.created[#W.created+1] = o; W.nid = W.nid + 1; W.pending[#W.pending+1] = { rid = W.nid, kind = "profile", o = o }; return W.nid end,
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
    if p.kind == "proxy" then
      local id = 50 + #W.proxies
      W.proxies[#W.proxies+1] = { id = id, name = p.o.name, ip = p.o.ip, port = p.o.port }
      W.env.on_game_profile_result(p.rid, { ok = true, proxy_id = id })
    elseif p.kind == "update" then
      for _, x in ipairs(W.profs) do if x.id == p.id then x.proxy_id = p.proxy_id end end
      W.env.on_game_profile_result(p.rid, { ok = true })
    else
      local nid = 300 + #W.profs
      W.profs[#W.profs+1] = { id = nid, name = p.o.name, proxy_id = p.o.proxy_id }
      W.env.on_game_profile_result(p.rid, { ok = true, profile_id = nid })
    end
  end
end
""")
lua.eval("setup")(src); W = lua.eval("W"); step = lua.eval("step")
for _ in range(400):
    T[0] += 600; step(py_post)
fails = []
def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: fails.append(m)
created = [dict(W.created[i]) for i in range(1, len(W.created) + 1)]
proxies = [dict(W.cproxies[i]) for i in range(1, len(W.cproxies) + 1)]
gname = fl._gname(fl.f["groups"][0])
check(sorted(c["name"] for c in created) == [f"{gname}-{c}" for c in "ABC"], f"3 profiles created, named group-A/B/C: {[c['name'] for c in created]}")
check(all(c["email"].startswith("new") and c["password"] == "PW" + c["email"][-1] for c in created), "email = login, stored password passed to core.game_profiles.create")
check(len(proxies) == 1 and proxies[0]["username"] == "pu" and proxies[0]["type"] == "socks5", f"one proxy created, with login ({len(proxies)})")
check(all(c.get("settings_profile_id") == 7 for c in created), "settings profile looked up by name and pinned (id 7)")
check(len({c["proxy_id"] for c in created}) == 1, "all three profiles of the group use the group's proxy")
check(fl.f["prov"]["done"] == 3 and not fl.f["prov"]["on"], f"server saw 3 successes and stopped ({fl.f['prov']['done']})")
logs = " ".join(str(W.logs[i]) for i in range(1, len(W.logs) + 1))
check("PW0" not in logs and "pp" not in logs.split(), "no password in the controller log")
check(all(fl.f["roster"][f"new{i}"]["profileId"] is not None for i in range(3)), "hello list links the new profiles to the roster")
check(not any(str(W.logs[i]).startswith("ERR") and "launch of profile" not in str(W.logs[i]) for i in range(1, len(W.logs) + 1)), "no controller errors (the fake Violet cannot launch)")

# ---- the group's proxy is replaced on the dashboard: the existing profiles must get the new proxy in Violet (create_proxy + update)
fl.secrets_import({"accounts": [], "proxies": [{"ip": "8.8.4.4", "port": "1081", "user": "pu2", "pw": "pp2"}]})
gid = fl.f["groups"][0]["id"]
check(fl.group_action({"action": "replace_proxy", "id": gid, "proxy": "8.8.4.4:1081"}).get("ok"), "group proxy replaced on the dashboard")
check(sum(1 for e in fl.f["roster"].values() if e.get("proxyFix")) == 3, "3 existing profiles are queued for the new proxy")
fl.prov_set({"action": "start", "pc": 1, "count": 1, "type": "socks5"})          # armed again (it stopped itself when the group was done)
for _ in range(700):
    T[0] += 600; step(py_post)
proxies = [dict(W.cproxies[i]) for i in range(1, len(W.cproxies) + 1)]
updates = [dict(W.updates[i]) for i in range(1, len(W.updates) + 1)]
check(len(proxies) == 2 and proxies[1]["ip"] == "8.8.4.4" and proxies[1]["username"] == "pu2", f"the new proxy was created once in Violet ({len(proxies)})")
check(len(updates) == 3 and len({u["proxy_id"] for u in updates}) == 1 and {u["id"] for u in updates} == {fl.f["roster"][f"new{i}"]["profileId"] for i in range(3)},
      f"each of the 3 profiles got the new proxy id once: {updates}")
check(not any(e.get("proxyFix") for e in fl.f["roster"].values()), "nothing left to fix on the server")
logs = " ".join(str(W.logs[i]) for i in range(1, len(W.logs) + 1))
check("pp2" not in logs and "PW0" not in logs, "no password in the controller log after the proxy change")
check("pp2" not in json.dumps(farm.s) and "PW0" not in json.dumps(farm.s), "no password in the saved state")
sys.exit(1 if fails else 0)
