"""기존 프로필 관리: real lua/farm_controller.lua (PC_ID=1) + real fleet.py / profmgr.py + a small fake Violet that implements
core.game_profiles.update the way the SDK reference describes it (only passed fields change, name "" clears, proxy_id 0 / settings_profile_id 0
remove, errors not_found / managed_proxy / rate_limited / timeout). Needs `pip install lupa`. Run: python tests/farm/run_update_lua.py"""
import json, os, sys
from lupa.lua51 import LuaRuntime
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
from farm import FarmStore
from fleet import Fleet

src = open(os.path.join(ROOT, "lua", "farm_controller.lua"), encoding="utf-8").read().replace("local PC_ID         = 0", "local PC_ID         = 1", 1).replace("PASTE_PROXYCHECK_TOKEN", "tok")
T = [1_700_000_000_000]
farm = FarmStore(None, clock=lambda: T[0])
fl = Fleet(farm); fl.set_pc({"pc": 1, "sessions": 1})
fl.import_roster({"accounts": [{"id": "old203"}]})          # a dashboard account whose profile is found by its name
seen_ops, posted = [], []

def py_post(url, body, auth):
    assert auth == "Bearer tok", auth
    data = json.loads(body); posted.append(body)
    if url.endswith("/api/fleet/hello"): res = fl.hello(data)
    elif url.endswith("/api/fleet/report"): res = fl.report(data)
    else: return 404, "{}"
    seen_ops.extend(o for o in res["ops"] if o["op"] == "update")
    return 200, json.dumps(res)

lua = LuaRuntime(unpack_returned_tuples=True)
lua.execute("""
function setup(src)
  W = { clock = 0, logs = {}, profs = {}, pending = {}, updates = {}, nid = 500, fail = {}, other = {} }
  W.profs[1] = { id = 100, name = "tower", game = "classic", running = true, current = true }
  for i = 201, 212 do W.profs[#W.profs + 1] = { id = i, name = "old" .. i, game = "classic" } end
  W.profs[#W.profs + 1] = { id = 213, mask = "ab***@mail.com", game = "classic" }        -- unnamed: Violet shows a masked e-mail
  W.profs[#W.profs + 1] = { id = 214, name = "busy", game = "classic", running = true }
  W.profs[#W.profs + 1] = { id = 300, name = "gms one", game = "gms" }
  W.profs[6].proxy_id, W.profs[6].settings_profile_id = 52, 7                            -- id 205 already has what will be asked
  W.proxies = { { id = 51, name = "p51", type = "socks5", ip = "5.5.5.1", port = 1080, auth = true, managed = false },
                { id = 52, name = "p52", type = "socks5", ip = "5.5.5.2", port = 1080, auth = true, managed = false },
                { id = 53, name = "p53", type = "http", ip = "5.5.5.3", port = 8080, auth = false, managed = false },
                { id = 54, name = "p54", type = "http", ip = "5.5.5.4", port = 8080, auth = false, managed = false },
                { id = 58, name = "sneaky", type = "socks5", ip = "5.5.5.8", port = 1080, auth = true, managed = false },   -- Violet refuses it (see step)
                { id = 59, name = "violet", type = "socks5", ip = "5.5.5.9", port = 1080, auth = true, managed = true } }
  local core = { stage = { LOGIN = 1, FIELD = 2 } }
  function core.get_update_time() return W.clock end
  function core.log(m) W.logs[#W.logs+1] = m end
  function core.log_error(m) W.logs[#W.logs+1] = "ERR " .. m end
  function core.terminate() W.terminated = true end
  function core.logout() end
  core.http = { post = function(url, body, ct, headers, cb) W.q = { url=url, body=body, headers=headers, cb=cb } end }
  core.login = { get_step = function() return 2 end, get_accounts = function() return {} end }
  core.autochar = { get_classes = function() return {"Hero"} end, get_status = function() return {request="none"} end, create = function() return true end, cancel = function() end }
  core.profiles = { list = function() return {{id=1,name="Hero",active=false},{id=7,name="Classic base",active=true}} end, get_active = function() return nil end, switch = function() return true end }
  core.object_manager = { get_local_player = function() return nil end }
  local function entry(p)
    return { id = p.id, name = p.name or p.mask, game = p.game, auto_relaunch = false, settings_profile_id = p.settings_profile_id,
             proxy_id = p.proxy_id, running = p.running == true, is_current = p.current == true }
  end
  local function called(what) W.other[#W.other+1] = what; return nil, "invalid" end
  core.game_profiles = {
    get_current = function() return entry(W.profs[1]) end,
    list = function() local o = {} for _, p in ipairs(W.profs) do o[#o+1] = entry(p) end return o end,
    proxies = function() return W.proxies end,
    get = function(id) for _, p in ipairs(W.profs) do if p.id == id then return entry(p) end end return nil end,
    update = function(id, ch)
      local copy = {} for k, v in pairs(ch) do copy[k] = v end
      W.updates[#W.updates+1] = { id = id, ch = copy, t = W.clock }
      W.nid = W.nid + 1; W.pending[#W.pending+1] = { rid = W.nid, id = id, ch = copy }; return W.nid
    end,
    delete = function() return called("delete") end, create = function() return called("create") end, create_proxy = function() return called("create_proxy") end,
    launch = function() return called("launch") end, terminate = function() return called("terminate") end,
    update_proxy = function() return called("update_proxy") end, delete_proxy = function() return called("delete_proxy") end,
  }
  local env = setmetatable({ core = core }, { __index = _G })
  local f = assert(loadstring(src, "farm_controller")); setfenv(f, env); f(); W.env = env
end
local function has_proxy(id) for _, x in ipairs(W.proxies) do if x.id == id then return x end end end
function step(post)
  W.clock = W.clock + 300
  if W.q then local q = W.q; W.q = nil; local status, body = post(q.url, q.body, q.headers["Authorization"]); q.cb({ status = status, body = body }) end
  W.env.on_tick(2)
  local p = table.remove(W.pending, 1)
  if not p then return end
  local prof
  for _, x in ipairs(W.profs) do if x.id == p.id then prof = x end end
  local mode = W.fail[p.id]; W.fail[p.id] = nil
  local res = { ok = true, profile_id = p.id }
  if not prof then res = { ok = false, error = "not_found" }
  elseif mode == "rate" then res = { ok = false, error = "rate_limited", message = "Too many requests" }
  elseif mode == "timeout" then res = { ok = false, error = "timeout" }                 -- lost: nothing changed
  elseif p.ch.proxy_id and p.ch.proxy_id ~= 0 and not has_proxy(p.ch.proxy_id) then res = { ok = false, error = "not_found" }
  elseif p.ch.proxy_id and (p.ch.proxy_id == 59 or p.ch.proxy_id == 58) then res = { ok = false, error = "managed_proxy", message = "This proxy belongs to another game account" }
  else
    if p.ch.name ~= nil then if p.ch.name == "" then prof.name = nil else prof.name = p.ch.name end end
    if p.ch.proxy_id ~= nil then prof.proxy_id = (p.ch.proxy_id ~= 0) and p.ch.proxy_id or nil end
    if p.ch.settings_profile_id ~= nil then prof.settings_profile_id = (p.ch.settings_profile_id ~= 0) and p.ch.settings_profile_id or nil end
    if mode == "timeout_applied" then res = { ok = false, error = "timeout" } end        -- went through, but the answer was lost
  end
  W.env.on_game_profile_result(p.rid, res)
end
""")
lua.eval("setup")(src); W = lua.eval("W"); step = lua.eval("step")
def spin(n):
    for _ in range(n):
        T[0] += 300; step(py_post)
def updates(): return [{"id": W.updates[i].id, "ch": dict(W.updates[i].ch), "t": W.updates[i].t} for i in range(1, len(W.updates) + 1)]
def wprof(pid): return next(dict(W.profs[i]) for i in range(1, len(W.profs) + 1) if W.profs[i].id == pid)
def setw(pid, **kw):
    for i in range(1, len(W.profs) + 1):
        if W.profs[i].id == pid:
            for k, v in kw.items(): W.profs[i][k] = v
def act(**body): return fl.pm.action(body)
def view(): return fl.public_state("profiles")["pm"]
def job(): return {int(k): (v["st"], v.get("err")) for k, v in view()["job"].items()}
fails = []
def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: fails.append(m)

spin(20)
v = view()
check([r["id"] for r in v["rows"]] == [100] + list(range(201, 215)) and v["tower"]["other"] == 1, "hello: every Classic profile is listed in Violet's order, the GMS one is not")
r213 = next(r for r in v["rows"] if r["id"] == 213); r205 = next(r for r in v["rows"] if r["id"] == 205)
check(r213["name"] == "ab***@mail.com" and r213["unnamed"] and (r205["proxy"], r205["settings"]) == ("5.5.5.2:1080", "Classic base"), "unnamed profile shows the masked e-mail; proxy host:port and settings profile name are resolved")
check([x["id"] for x in v["proxies"] if x.get("managed")] == [59] and v["settings"] == [{"id": 1, "name": "Hero"}, {"id": 7, "name": "Classic base"}] and v["tower"]["ctl"], "hello: managed proxy is marked, settings profiles come with ids, the controller is known to take `update`")
check(fl.f["roster"]["old203"]["profileId"] == 203, "the dashboard account is linked to its profile")
hello = next(json.loads(b) for b in posted if '"profiles"' in b)
check(set().union(*[set(p) for p in hello["profiles"]]) <= {"id", "name", "running", "proxyId", "game", "settingsId"} and set().union(*[set(p) for p in hello["proxies"]]) <= {"id", "name", "ip", "port", "managed"},
      "hello carries ids, names, host:port and flags only (nothing else of a profile / proxy)")

# ---- 1. bulk: names by pattern, every 3 profiles the next proxy, one settings profile; a running profile and the tower itself are skipped
ids = list(range(201, 213)) + [214, 300]
plan = act(action="preview", ids=ids, name={"pattern": "CW-{n}", "start": 1, "pad": 2}, proxy={"mode": "share", "ids": [51, 52, 53, 54, 58], "per": 3}, settings={"id": 7})
check(plan["errors"] == [] and plan["counts"] == {"change": 12, "skip": 1, "same": 0} and len(updates()) == 0, f"preview: 12 changes, 1 skipped (running), nothing sent yet {plan['counts']}")
tw = act(action="preview", ids=[100], name={"pattern": "T"})
check(tw["rows"][0]["skip"] == "running", "the tower's own profile (this game) is always skipped as running")
r = act(action="apply", ids=ids, name={"pattern": "CW-{n}", "start": 1, "pad": 2}, proxy={"mode": "share", "ids": [51, 52, 53, 54, 58], "per": 3}, settings={"id": 7})
check(r.get("ok") and r["queued"] == 12 and r["skipped"] == 1, "apply: 12 queued, 1 skipped")
t0 = W.clock
spin(120)
ups = updates()
check(len(ups) == 12 and [u["id"] for u in ups] == list(range(201, 213)), f"12 core.game_profiles.update calls, one per profile, in list order ({len(ups)})")
gaps = [b["t"] - a["t"] for a, b in zip(ups, ups[1:])]
check(min(gaps) >= 1100, f"update calls are at least 1.1 s apart (min gap {min(gaps)} ms)")
check(len([o for o in seen_ops if o["profile"] in range(201, 213)]) == 12 and len(seen_ops) == 12, "the server handed out exactly 12 ops (none for the running ones)")
check(ups[4]["ch"] == {"name": "CW-05"} and ups[0]["ch"] == {"name": "CW-01", "proxy_id": 51, "settings_profile_id": 7}, f"only the fields that differ are passed (id 205 had proxy + settings already): {ups[4]['ch']}")
check([wprof(i).get("proxy_id") for i in range(201, 213)] == [51] * 3 + [52] * 3 + [53] * 3 + [54] * 3, "every 3 profiles share the next proxy, in list order")
check(all(wprof(i)["name"] == f"CW-{i - 200:02d}" and wprof(i)["settings_profile_id"] == 7 for i in range(201, 213)), "names CW-01 .. CW-12 and settings profile 7 are in Violet")
j = job()
check(all(j[i] == ("done", None) for i in range(201, 213)) and j[214] == ("skipped", "running") and 300 not in j and 100 not in j, "rows: 12 done (seen in the next list), the running one skipped with reason 'running', GMS untouched")
check(wprof(214)["name"] == "busy" and wprof(100)["name"] == "tower" and wprof(300)["name"] == "gms one", "running / other-game profiles were not touched")
e = fl.f["roster"]["old203"]
check((e["profileId"], e["profName"], e["match"]) == (203, "CW-03", "ok") and fl._card_name("old203") == "CW-03", "the renamed profile of a dashboard account stays linked; the card name follows")

# ---- 2. the game closes: retry picks the skipped one up with its planned name
setw(214, running=False)
spin(210)                                                  # (the next regular hello tells the server)
check(act(action="retry") == {"ok": True, "queued": 1, "skipped": 0}, "retry: the profile that is no longer running is queued")
spin(60)
u = updates()[-1]
check(u["id"] == 214 and u["ch"] == {"name": "CW-13", "proxy_id": 58, "settings_profile_id": 7}, f"retry keeps what was planned for it (13th name, 5th proxy): {u['ch']}")
check(job()[214] == ("failed", "managed_proxy") and wprof(214)["name"] == "busy" and view()["job"]["214"].get("msg"), "Violet's managed_proxy answer is shown on the row with its message; the profile is unchanged")

# ---- 3. timeouts: never repeated blindly
n0 = len(updates())
W.fail[201], W.fail[202] = "timeout_applied", "timeout"
act(action="apply", ids=[201, 202], name={"each": {"201": "T-1", "202": "T-2"}})
spin(260)
check(len(updates()) == n0 + 2, "after 'timeout' no update is sent a second time on its own")
check(job()[201] == ("done", None) and job()[202] == ("failed", "timeout") and wprof(201)["name"] == "T-1" and wprof(202)["name"] == "CW-02", "the next list decides: one timeout had gone through (done), the other had not (failed: timeout)")
act(action="retry", ids=[202]); spin(60)
check(len(updates()) == n0 + 3 and wprof(202)["name"] == "T-2" and job()[202] == ("done", None), "the admin's retry sends exactly the one that is still missing")

# ---- 4. rate_limited: backs off and goes out again
n0 = len(updates()); W.fail[204] = "rate"
act(action="apply", ids=[204], settings={"id": 1}); spin(80)
check(len(updates()) == n0 + 2 and wprof(204)["settings_profile_id"] == 1 and job()[204] == ("done", None), "rate_limited: tried again after a pause, then done")

# ---- 5. the id's name changed under us / the game started meanwhile: the controller refuses
n0 = len(updates())
act(action="apply", ids=[206, 207], name={"each": {"206": "X-6", "207": "X-7"}})
setw(206, name="renamed in the menu"); setw(207, running=True)
spin(40)
check(len(updates()) == n0 and job()[206] == ("failed", "name_mismatch") and job()[207] == ("skipped", "running"), "controller checks right before the call: other name -> name_mismatch, running -> skipped; nothing sent to Violet")
setw(207, running=False)

# ---- 6. undo: everything changed in this session goes back (the unnamed profile gets its name cleared again)
act(action="apply", ids=[213], name={"each": {"213": "Named"}}, proxy={"mode": "one", "id": 52}); spin(60)
check(wprof(213)["name"] == "Named" and job()[213] == ("done", None), "the unnamed profile got a name")
spin(210)
before = view()["undo"]
r = act(action="undo")
spin(400)
check(before >= 12 and r["queued"] >= 11, f"undo queued the reverse updates ({r})")
check(wprof(213).get("name") is None and wprof(213).get("proxy_id") is None, "undo: name cleared (Violet shows the masked e-mail again), proxy removed")
check([wprof(i)["name"] for i in (201, 202, 204, 208, 212)] == ["old201", "old202", "old204", "old208", "old212"] and wprof(205).get("proxy_id") == 52 and wprof(201).get("proxy_id") is None and wprof(201).get("settings_profile_id") is None,
      "undo: old names, old proxies (or none) and old settings profiles are back")
check(fl.f["roster"]["old203"]["profName"] == "old203" and fl.f["roster"]["old203"]["profileId"] == 203, "undo: the dashboard link followed the name back")
j = job()
check(all(j[i] == ("done", None) for i in (201, 202, 203, 204, 205, 208, 212, 213)) and view()["undo"] == 0, "undo rows are verified against the list too; nothing is left to undo")
logs = [str(W.logs[i]) for i in range(1, len(W.logs) + 1)]
errs = [l for l in logs if l.startswith("ERR")]
check(all("update of profile" in l for l in errs) and len(errs) <= 6, f"controller errors are only the expected update failures ({len(errs)})")
check(len(W.other) == 0, "no other core.game_profiles request was made (no create / delete / launch / proxy edits)")
check(not any("@" in l for l in logs), "controller log holds profile ids only (no names / masked e-mails)")
sys.exit(1 if fails else 0)
