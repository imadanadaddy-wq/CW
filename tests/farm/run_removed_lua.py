"""What v0.6.0 took out stays out, in the real controller script against a fake Violet: a `tradetest` command (an old server) does
nothing, the tower sets no trade allowlist, the hello carries no class list, and a character is created without a class.
Needs `pip install lupa`. Run: python tests/farm/run_removed_lua.py"""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
ns = {"__name__": "helper", "__file__": os.path.join(HERE, "fake_violet.py")}
exec(open(os.path.join(HERE, "fake_violet.py"), encoding="utf-8").read(), ns)
Game, check = ns["Game"], ns["check"]

g = Game(cmd={"action": "tradetest", "target": "TowerChar", "tab": 4, "pos": 3, "count": 2, "meso": 1, "id": 111})
g.run(30)
check(not g.calls() and not g.W.trade_open, "a tradetest command: core.trade is never called (no request, no put_item, no cancel)")
check(len(g.beats()) >= 3 and not any("tradetest" in b for b in g.beats()) and not g.W.terminated, "... the reports go on, without a tradetest part, and the game stays open")
check(not any("ERR" in str(m) for m in g.logs()), "... and nothing is logged as an error")

g = Game(role="tower", cmd={"action": "idle"})
g.allow = ["Kim"]
g.run(30)
check(not g.calls(), "tower: an allow list in the reply (an old server) sets no trade allowlist")

hello = [b for b in g.bodies() if "profiles" in b]
check(hello and all("classes" not in b for b in hello), "the hello carries no class list (the jobs are the server's own four)")

import re as _re0
ns["SRC"] = _re0.sub(r'local SLOT_POS      = "[^"]*"', 'local SLOT_POS      = ""', ns["SRC"], count=1)   # the old ways, unless a test sets it
SRC_CLICK = ns["SRC"]
ns["SRC"] = ns["SRC"].replace('local CREATE_MODE   = "click"', 'local CREATE_MODE   = "autochar"', 1).replace(
    "local LOGIN_BY_CLICKS = true", "local LOGIN_BY_CLICKS = false", 1)     # Violet's Auto Char path and switch_character
# character creation: no class is passed to Violet's Auto Char (Classic: a new character is a Beginner)
g = Game(cmd={"action": "level", "needCreate": True, "class": "어쌔신", "profile": "어쌔신", "charName": None, "target": 15})
g.lua.execute("""
W.stage = 1
W.created = {}
core.profiles.list = function() return { {id=1,name="Hero"}, {id=2,name="어쌔신"}, {id=3,name="전사"} } end
W.active = W.active or "Hero"; W.sw = W.sw or {}
core.profiles.get_active = function() return { id = 1, name = W.active } end
core.profiles.switch = function(n) W.active = n; W.sw[#W.sw + 1] = n; return true end
core.autochar.create = function(...) W.created[#W.created + 1] = select("#", ...); W.req = "created"; return true end
core.autochar.get_status = function() return { request = W.req or "none", last_submitted_name = "NewChar" } end
""")
g.run(12)
made = list(g.W.created.values())
check(made == [0], f"core.autochar.create() is called once, with no arguments ({made})")
check(list(g.W.sw.values()) == ["어쌔신"], f"the job's settings profile goes on BEFORE the character is made ({list(g.W.sw.values())})")
rep = [b for b in g.bodies() if b.get("event") == "char_created"]
check(rep and rep[0].get("charName") == "NewChar" and rep[0].get("class") == "어쌔신", "char_created reports the name and the server's job (which picks the settings profile)")

g = Game(cmd={"action": "level", "needCreate": True, "class": "전사", "profile": "전사", "charName": None, "target": 15})
g.lua.execute("W.stage = 1; W.active = '전사'; core.profiles.list = function() return { {id=3,name='전사'} } end; core.profiles.get_active = function() return { id = 3, name = W.active } end; core.autochar.create = function() return false, 'module not ready' end")
g.run(12)
err = [b for b in g.bodies() if b.get("event") == "error"]
check(err and err[0].get("code") == "create_failed" and "module not ready" in err[0].get("msg", ""), "a refused create is reported as create_failed (never as bad_class)")
# no such settings profile: nothing is made; the dashboard is told only after a grace minute (a profile list can lag behind)
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "charName": None, "target": 15})
g.lua.execute("W.stage = 1; W.created = {}; core.autochar.create = function(...) W.created[#W.created + 1] = 1; return true end")
g.run(20)
early = [b for b in g.bodies() if b.get("event") == "error"]
g.run(60)
err = [b for b in g.bodies() if b.get("event") == "error"]
check(len(g.W.created) == 0 and not early and err and err[0].get("code") == "profile_missing",
      f"a missing job profile: no character is made, profile_missing only after the grace minute (early {len(early)}, later {len(err)})")
# after a run (in the field): creation profile first, Auto Login parked on an empty slot, then the logout - in that order
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "createProfile": "생성-DEX", "charName": None, "target": 15})
g.lua.execute("""W.stage = 2; W.order = {}; W.active = "전사"; W.set = {}; W.idx = 0
core.profiles.list = function() return { {id=3,name="전사"}, {id=4,name="궁수"}, {id=5,name="생성-DEX"} } end
core.profiles.get_active = function() return { id = 3, name = W.active } end
core.profiles.switch = function(n) W.order[#W.order + 1] = "switch:" .. n; W.active = n; W.idx = 0; return true end   -- the profile brings its own saved slot
core.get_setting = function(k) if k == "autos.auto_login.char_index" then return W.idx end; return true end
core.set_setting = function(k, v) W.order[#W.order + 1] = "set:" .. k .. "=" .. tostring(v); if k == "autos.auto_login.char_index" then W.idx = v end; return true end
core.logout = function() W.order[#W.order + 1] = "logout"; return true end""")
g.run(30)
order = list(g.W.order.values())
lo = order.index("logout") if "logout" in order else -1
sw = order.index("switch:생성-DEX") if "switch:생성-DEX" in order else 99
check(lo > sw and "set:autos.auto_login.char_index=6" in order[sw:lo] and "switch:궁수" not in order,
      f"field, next character: creation profile -> Auto Login slot parked again (6) -> only then logout ({order[:5]})")
# the new character comes straight into the field while the server has not heard of it yet: reported from there, no logout
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "createProfile": "생성-DEX", "charName": None, "target": 15})
g.lua.execute("""W.stage = 1; W.active = "생성-DEX"; W.req = "none"; W.out = 0
core.profiles.list = function() return { {id=4,name="궁수"}, {id=5,name="생성-DEX"} } end
core.profiles.get_active = function() return { id = 5, name = W.active } end
core.autochar.create = function() W.req = "created"; W.stage = 2; return true end
core.autochar.get_status = function() return { request = W.req, last_submitted_name = "Darakoray" } end
core.logout = function() W.out = W.out + 1; return true end""")
g.run(15)
rep = [b for b in g.bodies() if b.get("event") == "char_created"]
check(g.W.out == 0 and rep and rep[0].get("charName") == "Darakoray", f"made and straight into the field: char_created from the field, no logout (logouts {g.W.out})")
# the new character in the game: the LEVELING profile goes on (the creation profile was only for making it)
g = Game(cmd={"action": "level", "needCreate": False, "class": "궁수", "profile": "궁수", "createProfile": "생성-DEX", "charName": "Kim", "target": 15})
g.lua.execute("""W.stage = 2; W.active = "생성-DEX"; W.sw = {}
core.profiles.list = function() return { {id=4,name="궁수"}, {id=5,name="생성-DEX"} } end
core.profiles.get_active = function() return { id = 5, name = W.active } end
core.profiles.switch = function(n) W.sw[#W.sw + 1] = n; W.active = n; return true end""")
g.run(15)
ps = [b for b in g.bodies() if b.get("event") == "profile_set"]
check(list(g.W.sw.values()) == ["궁수"] and ps and ps[0].get("profile") == "궁수", f"in the game: creation profile -> leveling profile ({list(g.W.sw.values())})")
# a brand-new account at character select (워커 profile): the creation profile goes on before the character is made
g = Game(cmd={"action": "level", "needCreate": True, "class": "전사", "profile": "전사", "createProfile": "생성-STR", "charName": None, "target": 15})
g.lua.execute("""W.stage = 1; W.active = "워커"; W.sw = {}; W.created = {}
core.profiles.list = function() return { {id=1,name="워커"}, {id=3,name="전사"}, {id=6,name="생성-STR"} } end
core.profiles.get_active = function() return { id = 1, name = W.active } end
core.profiles.switch = function(n) W.sw[#W.sw + 1] = n; W.active = n; return true end
core.autochar.create = function(...) W.created[#W.created + 1] = W.active; return true end""")
g.run(15)
check(list(g.W.sw.values()) == ["생성-STR"] and list(g.W.created.values())[:1] == ["생성-STR"], f"new account: 워커 -> 생성-STR, then the character is made ({list(g.W.sw.values())}, {list(g.W.created.values())})")
# at character select: the slot index is raised past the account's characters (index >= count is empty), then the worker picks by name
g = Game(cmd={"action": "level", "needCreate": False, "class": "궁수", "profile": "궁수", "charName": "Kim", "target": 15})
g.lua.execute("""W.stage = 1; W.idx = 0; W.sw = {}
core.login.get_char_count = function() return 8 end
core.get_setting = function(k) if k == "autos.auto_login.char_index" then return W.idx end; return true end
core.set_setting = function(k, v) if k == "autos.auto_login.char_index" then W.idx = v end; return true end
core.login.switch_character = function(n) W.sw[#W.sw + 1] = n; return true end""")
g.run(15)
check(g.W.idx == 8 and list(g.W.sw.values())[:1] == ["Kim"], f"char select: slot parked past 8 characters ({g.W.idx}), the worker logs Kim in by name")
# the tower never touches Auto Login
g = Game(role="tower", cmd={"action": "idle"})
g.lua.execute("W.idx = 0; core.get_setting = function() return W.idx end; core.set_setting = function(k, v) W.idx = 99; return true end")
g.run(10)
check(g.W.idx == 0, "tower: Auto Login slot is left alone")
# Classic World: character select is step 3 (world 1, channel 2, select 3, creation 4); the character count tells it
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "createProfile": "생성-궁수", "charName": None, "target": 15})
g.lua.execute("""W.stage = 1; W.created = {}; W.step = 3
core.login.get_step = function() return W.step end
core.login.get_char_count = function() if W.step == 3 then return 0 end; return nil end
core.profiles.list = function() return { {id=4,name="궁수"}, {id=5,name="생성-궁수"} } end
core.profiles.get_active = function() return { id = 5, name = "생성-궁수" } end
core.autochar.create = function(...) W.created[#W.created + 1] = 1; return true end""")
g.run(10)
made3 = len(g.W.created)
g2 = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "createProfile": "생성-궁수", "charName": None, "target": 15})
g2.lua.execute("""W.stage = 1; W.created = {}
core.login.get_step = function() return 4 end
core.login.get_char_count = function() return nil end
core.profiles.get_active = function() return { id = 5, name = "생성-궁수" } end
core.profiles.list = function() return { {id=5,name="생성-궁수"} } end
core.autochar.create = function(...) W.created[#W.created + 1] = 1; return true end""")
g2.run(10)
check(made3 == 1 and len(g2.W.created) == 0, f"Classic step 3 with a character count = character select: created ({made3}); step 4 (creation screen): nothing ({len(g2.W.created)})")
# Auto Char's ambient checkbox on: it is switched off before the one-shot create
g = Game(cmd={"action": "level", "needCreate": True, "class": "전사", "profile": "전사", "charName": None, "target": 15})
g.lua.execute("""W.stage = 1; W.created = {}; W.off = 0; W.active = "전사"
core.profiles.list = function() return { {id=3,name="전사"} } end
core.profiles.get_active = function() return { id = 3, name = W.active } end
core.autochar.get_status = function() return { request = "none", enabled = (W.off == 0) } end
core.autochar.disable = function() W.off = W.off + 1; return true end
core.autochar.create = function(...) W.created[#W.created + 1] = 1; return true end""")
g.run(12)
check(g.W.off >= 1 and len(g.W.created) >= 1, f"ambient Auto Char is switched off first, then the character is made (off {g.W.off}, created {len(g.W.created)})")
# 21 run: the quest ids the server names are read with core.quester and their state is in every heartbeat
g = Game(cmd={"action": "level", "needCreate": False, "class": "궁수", "profile": "궁수", "charName": "Kim", "target": 22, "quests": [1001, 1002]})
g.lua.execute("core.quester = { get_quest_state = function(id) if id == 1001 then return 2 end return 1 end }")
g.run(12)
qs = [b.get("quests") for b in g.beats() if "quests" in b]
check(qs and qs[-1] == {"1001": 2, "1002": 1}, f"quest states are reported for the named ids ({qs[-1:] if qs else qs})")
g = Game(cmd={"action": "level", "needCreate": False, "class": "궁수", "profile": "궁수", "charName": "Kim", "target": 15, "quests": []})
g.run(12)
check(not any("quests" in b for b in g.beats()), "no quest ids: no quest part in the report")

# ---- creation by clicks (Classic World login screens, ids as the ui_dump showed them)
ns["SRC"] = SRC_CLICK
UI = r"""
W.step = 3; W.chars = 0; W.stats = {10, 6, 5, 4}; W.pool = 0; W.box = nil; W.made = nil; W.checks = 0; W.reject = W.reject or 1
W.ac_cancel = 0; W.ac_created = 0
core.autochar.create = function() W.ac_created = W.ac_created + 1; return true end
core.autochar.cancel = function() W.ac_cancel = W.ac_cancel + 1; W.acreq = "none"; return true end
core.autochar.get_status = function() return { request = W.acreq or "none", enabled = false } end
core.login.get_step = function() return W.step end
core.login.get_char_count = function() if W.step == 3 then return W.chars end; return nil end
core.login.get_empty_slot_count = function() if W.step == 3 then return 3 - W.chars end; return nil end
local function C(id, en, on, extra)
  local c = { id = id }
  function c:get_id() return self.id end
  function c:is_enabled() return en() end
  function c:is_visible() return true end
  function c:click() if self.modal then return false, "a dialog box is waiting for an answer" end; if not en() then return false, "disabled" end; on(); return true end
  function c:get_position() return self.pos or { x = 0, y = 0 } end
  function c:get_size() return self.size or { width = 10, height = 10 } end
  if extra then for k, v in pairs(extra) do c[k] = v end end
  return c
end
local function Win(x, y, w, h, kind, ctls, extra)
  local o = { ctls = ctls }
  function o:get_position() return { x = x, y = y } end
  function o:get_size() return { width = w, height = h } end
  function o:get_kind() return kind end
  function o:get_controls() return self.ctls end
  if extra then for k, v in pairs(extra) do o[k] = v end end
  return o
end
local T = function() return true end

local name_box = { text = "" }
core.input = core.input or {}
core.input.press_key = function() error("no local player") end
core.input.call_wndproc = function(msg, wp, lp)              -- this game answers its boxes to Enter sent as a window message only
  if msg == 0x0100 and wp == 0x0D then
    if W.box == "avail" then
      W.box = nil; W.made = { name = name_box.text, s = { W.stats[1], W.stats[2], W.stats[3], W.stats[4] } }; W.chars = W.chars + 1; W.step = 3
    elseif W.box == "taken" then
      W.box = nil
    end
  end
  return 0
end
core.game_ui = { get_windows = function()
  local ws = {}
  -- a page of the same scene off screen (must never be used)
  ws[#ws + 1] = Win(112, -779, 800, 600, "window", { C(2002, T, function() W.offscreen_click = true end), C(2001, T, T), C(2003, T, T) })
  if W.step == 3 then
    ws[#ws + 1] = Win(112, 36, 800, 600, "window", { C(2001, function() return W.chars > 0 end, T), C(2002, T, function() W.step = 4; W.stats = {10, 6, 5, 4}; W.pool = 0 end), C(2003, T, T) })
  elseif W.step == 4 then
    local cs = {
      C(5000, T, T, { set_text = function(self, v) name_box.text = v; return true end, get_text = function(self) return name_box.text end }),
      C(2000, T, function() W.box = "checkonly" end),                       -- CHECK: its OK only closes the box (the case seen in the game)
      C(2001, T, function() W.checks = W.checks + 1; W.box_t = W.clock; if W.checks <= W.reject then W.box = "taken" else W.box = "avail" end end), C(2002, T, T) }
    for i = 0, 3 do
      cs[#cs + 1] = C(4000 + 2 * i, function() return W.stats[i + 1] > 4 end, function() W.stats[i + 1] = W.stats[i + 1] - 1; W.pool = W.pool + 1 end)
      cs[#cs + 1] = C(4001 + 2 * i, function() return W.pool > 0 and W.stats[i + 1] < 13 end, function() W.stats[i + 1] = W.stats[i + 1] + 1; W.pool = W.pool - 1 end)
    end
    ws[#ws + 1] = Win(112, 36, 800, 600, "window", cs)
    if W.box == "taken" then
      ws[#ws + 1] = Win(388, 289, 249, 142, "dialog", {}, { press_key = function() return false, "ignored" end, click_at = function() return false, "a dialog box is waiting for an answer" end })
    elseif W.box == "checkonly" then
      ws[#ws + 1] = Win(386, 268, 251, 144, "dialog", { C(1000, T, function() W.box = nil end), C(1001, T, T) })
    elseif W.box == "avail" and W.clock < (W.box_t or 0) + 300 then
      ws[#ws + 1] = Win(386, 268, 251, 144, "dialog", {})                   -- just opened: no buttons yet
    elseif W.box == "avail" then
      ws[#ws + 1] = Win(386, 268, 251, 144, "dialog", { C(1000, T, T, { modal = true, pos = { x = 456, y = 376 }, size = { width = 50, height = 23 } }),
                                                        C(1001, T, T, { modal = true, pos = { x = 516, y = 376 }, size = { width = 50, height = 23 } }) })
    end
  end
  return ws
end }
"""
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "createProfile": "생성-궁수", "charName": None, "target": 15})
g.lua.execute("W.stage = 1; W.acreq = 'pending'" + UI)
g.run(40)
made = g.W.made
rep = [b for b in g.bodies() if b.get("event") == "char_created"]
check(made is not None and list(made.s.values()) == [5, 12, 4, 4] and g.W.checks == 2,
      f"clicks, 궁수: Create -> stats STR 5 / DEX 12 / INT 4 / LUK 4 -> a taken name is closed and another tried -> OK ({dict(made.s) if made else None}, checks {g.W.checks})")
check(rep and rep[0].get("charName") == made.name and 4 <= len(made.name) <= 10, f"clicks: char_created carries the typed name ({made.name if made else None})")
check(g.W.ac_cancel >= 1 and g.W.ac_created == 0 and not g.W.offscreen_click, "clicks: Violet's own Auto Char run is cancelled and never started; off-screen pages are never clicked")
enter_lines = [m for m in g.logs() if "create: Enter," in m]
check(enter_lines and all("window message" in m for m in enter_lines), f"clicks: every box is answered by the first Enter, a window message ({enter_lines[:3]})")
for job, want in (("전사", [12, 5, 4, 4]), ("어쌔신", [4, 5, 4, 12])):
    g = Game(cmd={"action": "level", "needCreate": True, "class": job, "profile": job, "charName": None, "target": 15})
    g.lua.execute("W.stage = 1; W.reject = 0" + UI)
    g.run(30)
    check(g.W.made is not None and list(g.W.made.s.values()) == want, f"clicks, {job}: stats {list(g.W.made.s.values()) if g.W.made else None}")
# a character the server knows but the account no longer has: no login try, the server is told after 20 s
g = Game(cmd={"action": "level", "needCreate": False, "class": "전사", "profile": "전사", "charName": "Gone", "target": 15})
g.lua.execute("""W.stage = 1; W.sw = {}
core.login.get_step = function() return 3 end
core.login.get_char_count = function() return 1 end
core.login.get_characters = function() return { { id = 1, index = 0, name = "Other", ghost = false } } end
core.login.switch_character = function(n) W.sw[#W.sw + 1] = n; return true end""")
g.run(30)
miss = [b for b in g.bodies() if b.get("event") == "char_missing"]
check(len(g.W.sw) == 0 and miss and miss[0].get("charName") == "Gone", f"character gone: no login try, char_missing after 20 s ({len(miss)})")
ns["SRC"] = SRC_CLICK.replace("local LOGIN_BY_CLICKS = true", "local LOGIN_BY_CLICKS = false", 1)
g = Game(cmd={"action": "level", "needCreate": False, "class": "전사", "profile": "전사", "charName": "Fresh", "target": 15})
g.lua.execute("""W.stage = 1; W.sw = {}
core.login.get_step = function() return 3 end
core.login.get_char_count = function() return 1 end
core.login.get_characters = function() if W.clock < 3000 then return {} end; return { { id = 1, index = 0, name = "Fresh", ghost = false } } end
core.login.switch_character = function(n) W.sw[#W.sw + 1] = n; return true end""")
g.run(8)
check(list(g.W.sw.values())[:1] == ["Fresh"] and not [b for b in g.bodies() if b.get("event") == "char_missing"], "a fresh character: login once it shows up in the list")
ns["SRC"] = SRC_CLICK
# Classic: login by "Select a character" (2001) + Enter on the pick box; the character goes to the front first; no switch_character
LOGIN_UI = r"""
W.stage = 1; W.step = 3; W.box = nil; W.sw = {}; W.front = {}
W.list = { { id = 1, index = 0, name = "Old", ghost = false }, { id = 2, index = 1, name = "Kim", ghost = false } }
core.login.get_step = function() return W.step end
core.login.get_char_count = function() if W.step == 3 then return #W.list end; return nil end
core.login.get_characters = function() if W.step == 3 then return W.list end; return nil end
core.login.move_character_to_front = function(c) W.front[#W.front + 1] = c.name
  for _, x in ipairs(W.list) do if x.name == c.name then x.index = 0 else x.index = x.index + 1 end end; return true end
core.login.switch_character = function(n) W.sw[#W.sw + 1] = n; return true end
local function C(id, on) return { get_id = function() return id end, is_enabled = function() return true end, click = function() on(); return true end } end
local function Win(y, w, h, kind, cs) return { get_position = function() return { x = 112, y = y } end, get_size = function() return { width = w, height = h } end,
  get_kind = function() return kind end, get_controls = function() return cs end } end
core.game_ui = { get_windows = function()
  local ws = { Win(36, 800, 600, "window", { C(2001, function() W.box = "pick" end), C(2002, function() end), C(2003, function() end) }) }
  if W.box == "pick" then ws[#ws + 1] = Win(241, 333, 238, "dialog", { C(3000, function() end), C(2001, function() end) }) end
  return ws end }
core.input = core.input or {}
core.input.call_wndproc = function(msg, wp) if msg == 0x0100 and wp == 0x0D and W.box == "pick" then
  W.box = nil; local first; for _, x in ipairs(W.list) do if x.index == 0 then first = x.name end end; W.in_as = first; W.stage = 2 end; return 0 end
"""
g = Game(cmd={"action": "level", "needCreate": False, "class": "전사", "profile": "전사", "charName": "Kim", "target": 15})
g.lua.execute(LOGIN_UI)
g.run(20)
check(g.W.in_as == "Kim" and list(g.W.front.values()) == ["Kim"] and len(g.W.sw) == 0,
      f"login by clicks: Kim to the front, Select a character, Enter on the pick box -> in the game as Kim (as {g.W.in_as}, front {list(g.W.front.values())}, switch_character {len(g.W.sw)})")
# the first field after a login with a notice box on it: Enter first, the leveling profile only after the box is gone
g = Game(cmd={"action": "level", "needCreate": False, "class": "어쌔신", "profile": "어쌔신", "charName": "Kim", "target": 15})
g.lua.execute("""W.stage = 2; W.box = true; W.order = {}; W.active = "워커"
core.profiles.list = function() return { {id=1,name="워커"}, {id=4,name="어쌔신"} } end
core.profiles.get_active = function() return { id = 1, name = W.active } end
core.profiles.switch = function(n) W.order[#W.order + 1] = "switch:" .. n; W.active = n; return true end
core.game_ui = { get_windows = function() if not W.box then return {} end
  return { { get_kind = function() return "dialog" end, get_size = function() return { width = 249, height = 142 } end,
             get_position = function() return { x = 388, y = 289 } end, get_controls = function() return {} end } } end }
core.input = core.input or {}
core.input.call_wndproc = function(msg, wp) if msg == 0x0100 and wp == 0x0D and W.box then W.box = false; W.order[#W.order + 1] = "enter" end; return 0 end""")
g.run(15)
order = list(g.W.order.values())
check(order[:2] == ["enter", "switch:어쌔신"], f"first field: Enter on the notice box, then the leveling profile ({order[:3]})")
# in the field as another character (21 run: back to the first one): parked, logout, then the login above
g = Game(cmd={"action": "level", "needCreate": False, "class": "전사", "profile": "전사", "charName": "Other", "target": 15})
g.lua.execute("""W.stage = 2; W.out = 0; W.sw = {}; W.idx = 0
core.get_setting = function(k) if k == "autos.auto_login.char_index" then return W.idx end; return true end
core.set_setting = function(k, v) if k == "autos.auto_login.char_index" then W.idx = v end; return true end
core.logout = function() W.out = W.out + 1; return true end
core.login.switch_character = function(n) W.sw[#W.sw + 1] = n; return true end""")
g.run(12)
check(g.W.out >= 1 and g.W.idx == 6 and len(g.W.sw) == 0, f"field, wrong character: parked + logout, no switch_character (logouts {g.W.out})")
# no slot left: nothing is clicked, the server hears no_slot
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "charName": None, "target": 15})
g.lua.execute("W.stage = 1" + UI + "\nW.chars = 3")
g.run(10)
err = [b for b in g.bodies() if b.get("event") == "error"]
check(g.W.step == 3 and err and err[0].get("code") == "no_slot", "clicks: all slots used -> no_slot, nothing clicked")
# after a run in the field (click mode): no profile switch, Auto Login parked, then logout
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "createProfile": "생성-DEX", "charName": None, "target": 15})
g.lua.execute("""W.stage = 2; W.order = {}; W.idx = 0
core.profiles.switch = function(n) W.order[#W.order + 1] = "switch:" .. n; return true end
core.get_setting = function(k) if k == "autos.auto_login.char_index" then return W.idx end; return true end
core.set_setting = function(k, v) W.order[#W.order + 1] = "set"; if k == "autos.auto_login.char_index" then W.idx = v end; return true end
core.logout = function() W.order[#W.order + 1] = "logout"; return true end""")
g.run(15)
order = list(g.W.order.values())
check("logout" in order and not any(x.startswith("switch") for x in order) and order.index("set") < order.index("logout"),
      f"clicks, field: parked then logout, no profile switch for the creation ({order[:4]})")
# 21 run #2 (crash): the next character is wanted while the farming profile plays. The home profile (워커, no farming script) goes on
# first, the logout only 5 s after it, Auto Login parked and saved in that profile before it, and one logout only
g = Game(cmd={"action": "level", "needCreate": True, "class": "어쌔신", "profile": "어쌔신", "charName": None, "target": 15})
g.lua.execute("""W.stage = 2; W.order = {}; W.idx = 1; W.active = "어쌔신"
core.profiles.list = function() return { {id=1,name="워커"}, {id=4,name="어쌔신"} } end
core.profiles.get_active = function() return { id = 1, name = W.active } end
core.profiles.switch = function(n) W.order[#W.order + 1] = "switch:" .. n; W.active = n; W.idx = 1; W.sw_t = W.clock; return true end
core.profiles.save = function(o) W.order[#W.order + 1] = "save:" .. tostring(o and o.keys and o.keys[1]); return true end
core.get_setting = function(k) if k == "autos.auto_login.char_index" then return W.idx end; return true end
core.set_setting = function(k, v) W.order[#W.order + 1] = "set"; if k == "autos.auto_login.char_index" then W.idx = v end; return true end
core.logout = function() W.order[#W.order + 1] = "logout"; W.lo_t = W.clock; return true end""")
g.run(18)
order = list(g.W.order.values())
sw = order.index("switch:워커") if "switch:워커" in order else 99
lo = order.index("logout") if "logout" in order else -1
check(sw < lo and "set" in order[sw:lo] and "save:autos.auto_login.char_index" in order[sw:lo] and order.count("logout") == 1
      and g.W.lo_t - g.W.sw_t >= 5000 and g.W.idx == 6,
      f"field, next character: 워커 profile first, 5 s, slot parked + saved, then ONE logout ({order[:8]}, {(g.W.lo_t or 0) - (g.W.sw_t or 0)} ms)")
# the login screen with the farming profile still on: the home profile first, then the character is made
g = Game(cmd={"action": "level", "needCreate": True, "class": "어쌔신", "profile": "어쌔신", "charName": None, "target": 15})
g.lua.execute("W.stage = 1; W.reject = 0" + UI + """
W.active = "어쌔신"; W.sws = {}
core.profiles.list = function() return { {id=1,name="워커"}, {id=4,name="어쌔신"} } end
core.profiles.get_active = function() return { id = 1, name = W.active } end
core.profiles.switch = function(n) W.sws[#W.sws + 1] = n; W.active = n; return true end""")
g.run(30)
check(list(g.W.sws.values()) == ["워커"] and g.W.made is not None, f"login screen: 워커 profile first, then the character is made ({list(g.W.sws.values())}, made {g.W.made is not None})")
# Create taken, but the game leaves character select (back to the world / login page, whose page also has 2001-2003): nothing is
# clicked there; the console says what was on screen
g = Game(cmd={"action": "level", "needCreate": True, "class": "전사", "profile": "전사", "charName": None, "target": 15})
g.lua.execute("W.stage = 1; W.reject = 0" + UI + """
W.title_clicks = 0
local base = core.game_ui.get_windows
local function mk(id) return { get_id = function() return id end, is_enabled = function() return true end,
  click = function() W.title_clicks = W.title_clicks + 1; return true end } end
core.game_ui.get_windows = function()
  if W.step == 4 then W.step = 1 end
  if W.step == 1 then
    return { { get_position = function() return { x = 112, y = 36 } end, get_size = function() return { width = 800, height = 600 } end,
               get_kind = function() return "window" end, get_controls = function() return { mk(2001), mk(2002), mk(2003) } end } }
  end
  return base()
end""")
g.run(25)
check(g.W.title_clicks == 0 and any("no creation screen 15 s after Create" in m for m in g.logs()),
      f"left character select after Create: no click on another login page, the screen is logged (clicks {g.W.title_clicks})")
# 21 run #3: back to the FIRST character. "Select a character" logs in the one the game has selected (the one that just played),
# so "to the front" of a character already first does nothing. The page's list moves the selection; without one, the other ways
# are tried in turn after each wrong login, then the worker stops (login_failed) instead of looping
SEL_UI = r"""
W.stage = 1; W.step = 3; W.box = nil; W.sw = {}; W.front = {}; W.logins = {}; W.in_as = "Triashoune"; W.selname = "Triashoune"
W.list = { { id = 1, index = 0, name = "Treazaibi", ghost = false }, { id = 2, index = 1, name = "Jatijia", ghost = false }, { id = 3, index = 2, name = "Triashoune", ghost = false } }
core.login.get_step = function() return W.step end
core.login.get_char_count = function() if W.stage == 1 then return #W.list end; return nil end
core.login.get_characters = function() if W.stage == 1 then return W.list end; return nil end
core.login.move_character_to_front = function(c) W.front[#W.front + 1] = c.name
  local at; for _, x in ipairs(W.list) do if x.name == c.name then at = x.index end end
  for _, x in ipairs(W.list) do if x.name == c.name then x.index = 0 elseif x.index < at then x.index = x.index + 1 end end; return true end
core.login.switch_character = function(n) W.sw[#W.sw + 1] = n; if W.switch_works then W.selname = n; W.box = "pick" end; return true end
core.logout = function() W.stage = 1; return true end
core.object_manager.get_local_player = function() return { is_valid = function() return true end, get_name = function() return W.in_as end, get_level = function() return 7 end } end
local function C(id, on) return { get_id = function() return id end, is_enabled = function() return true end, click = function() on(); return true end } end
local function sel_index() for _, x in ipairs(W.list) do if x.name == W.selname then return x.index end end end
core.game_ui = { get_windows = function()
  if W.stage ~= 1 then return {} end
  local page = { get_position = function() return { x = 112, y = 36 } end, get_size = function() return { width = 800, height = 600 } end,
    get_kind = function() return "window" end,
    get_controls = function() return { C(2001, function() W.box = "pick" end), C(2002, function() end), C(2003, function() end) } end }
  if W.haslist then
    page.get_list = function() return { get_count = function() return #W.list end, get_selected = function() return sel_index() end,
      select = function(self, i) for _, x in ipairs(W.list) do if x.index == i then W.selname = x.name end end; return true end } end
  end
  local ws = { page }
  if W.box == "pick" then ws[#ws + 1] = { get_position = function() return { x = 346, y = 241 } end, get_size = function() return { width = 333, height = 238 } end,
    get_kind = function() return "dialog" end, get_controls = function() return {} end } end
  return ws end }
core.input = core.input or {}
core.input.call_wndproc = function(msg, wp) if msg == 0x0100 and wp == 0x0D and W.box == "pick" then
  W.box = nil; W.in_as = W.selname; W.logins[#W.logins + 1] = W.selname; W.stage = 2 end; return 0 end
"""
cmd3 = {"action": "level", "needCreate": False, "class": "어쌔신", "profile": "어쌔신", "charName": "Treazaibi", "target": 21}
g = Game(cmd=cmd3)
g.lua.execute(SEL_UI + "\nW.haslist = true")
g.run(30)
check(list(g.W.logins.values()) == ["Treazaibi"] and not list(g.W.front.values()) and not list(g.W.sw.values()),
      f"21 run #3, the page has a character list: the selection moves to the first character, one login, the right one ({list(g.W.logins.values())})")
g = Game(cmd=cmd3)
g.lua.execute(SEL_UI + "\nW.switch_works = true")
g.run(30)
check(list(g.W.logins.values()) == ["Treazaibi"] and list(g.W.sw.values()) == ["Treazaibi"],
      f"no list, first character: switch_character first (Enter on its box), the right one ({list(g.W.logins.values())})")
g = Game(cmd=cmd3)
g.lua.execute(SEL_UI)
g.run(150)
errs = [b for b in g.bodies() if b.get("event") == "error" and b.get("code") == "login_failed"]
check(list(g.W.logins.values()) == ["Triashoune", "Triashoune"] and errs and g.W.stage == 1,
      f"no way gets it selected: two wrong logins (switch, Select), then login_failed and no more tries ({list(g.W.logins.values())}, errors {len(errs)})")
# "Having trouble logging in?" after Select: the game refuses the character (whole proxies, 2026-12-08). Told to the server
# (login_refused), one more try a minute later, then a 10 min pause - no hammering on the same IP
g = Game(cmd={"action": "level", "needCreate": False, "class": "궁수", "profile": "궁수", "charName": "Jatijia", "target": 21})
g.lua.execute(SEL_UI + """
W.selname = "Jatijia"; W.selects = 0
local base_win = core.game_ui.get_windows
core.game_ui.get_windows = function()
  local ws = base_win()
  if W.stage == 1 and W.box == "refuse" then ws[#ws + 1] = { get_position = function() return { x = 388, y = 289 } end,
    get_size = function() return { width = 249, height = 142 } end, get_kind = function() return "dialog" end, get_controls = function() return {} end } end
  for _, w in ipairs(ws) do
    local gc = w.get_controls
    w.get_controls = function() local cs = gc(); for _, c in ipairs(cs) do if c.get_id() == 2001 then local ck = c.click; c.click = function() W.selects = W.selects + 1; return ck() end end end; return cs end
  end
  return ws
end
core.input.call_wndproc = function(msg, wp) if msg == 0x0100 and wp == 0x0D then
  if W.box == "pick" then W.box = "refuse" elseif W.box == "refuse" then W.box = nil end end; return 0 end""")
g.run(150)
refused = [b for b in g.bodies() if b.get("event") == "error" and b.get("code") == "login_refused"]
check(len(refused) == 2 and g.W.selects == 2 and g.W.stage == 1 and any("no new try for 10 min" in m for m in g.logs()),
      f"refused at character select: told to the server, once more a minute later, then a 10 min pause ({len(refused)} reports, {g.W.selects} Selects)")
# packets at the login screens are READ (never sent or blocked): the name answer 0x7C ("too quick") retries the SAME name after the
# gap, 0x0014 says the character was made, and the stats the game sent (0x008A) are logged
PK = r"""
local function PKT(op, fields)
  local i = 0
  local p = {}
  function p:get_opcode() return op end
  function p:set_offset() end
  function p:decode_4() i = i + 1; return fields[i] end
  function p:decode_1() i = i + 1; return fields[i] end
  function p:decode_string() i = i + 1; return fields[i] end
  function p:decode_buffer() return nil end
  return p
end
W.sent = {}
local orig_on = nil
"""
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "charName": None, "target": 15})
g.lua.execute("W.stage = 1; W.reject = 0" + UI + PK + """
local ws0 = core.game_ui.get_windows
core.game_ui.get_windows = function()
  local ws = ws0()
  for _, w in ipairs(ws) do
    for _, c in ipairs(w:get_controls() or {}) do
      if c.id == 2001 and W.step == 4 and not c.wrapped then
        c.wrapped = true
        local on = c.click
        c.click = function(self)
          W.oks = (W.oks or 0) + 1
          local nm = name_box.text
          W.sent[#W.sent + 1] = nm
          W.tx = W.tx or {}
          table.insert(W.tx, function()
            assert(on_packet_send(PKT(0x0081, { nm })) == true)
            if W.oks == 1 then
              assert(on_packet_recv(PKT(0x0013, { nm, 0x7C })) == true); W.box = "taken"
            else
              assert(on_packet_recv(PKT(0x0013, { nm, 0x00 })) == true); W.box = "avail"
            end
          end)
          return true
        end
      end
    end
  end
  if W.tx and #W.tx > 0 then local f = table.remove(W.tx, 1); f() end
  if W.made and not W.pk_made then
    W.pk_made = true
    on_packet_send(PKT(0x008A, { W.made.name, W.made.s[1], W.made.s[2], W.made.s[3], W.made.s[4] }))
    on_packet_recv(PKT(0x0014, {}))
  end
  return ws
end""")
g.run(60)
sent = list(g.W.sent.values())
check(len(sent) == 2 and sent[0] == sent[1] and g.W.made is not None and any("checked too quickly (0x7C)" in m for m in g.logs())
      and any("the server made" in m and "DEX 12" in m for m in g.logs()),
      f"name answer 0x7C: the same name once more after the gap, then made; the sent stats are logged ({sent})")
# SLOT_POS set: the character is picked by CLICKING its place (no move_character_to_front / switch_character), and the game's own login
# request (0x0079) names who goes in
import re as _re
ns["SRC"] = _re.sub(r'local SLOT_POS      = "[^"]*"', 'local SLOT_POS      = "312,330;462,330;612,330"', SRC_CLICK, count=1)
assert ns["SRC"] != SRC_CLICK
g = Game(cmd=cmd3)
g.lua.execute(SEL_UI + PK + """
local base_sel = core.game_ui.get_windows
core.game_ui.get_windows = function()
  local ws = base_sel()
  if ws[1] then
    ws[1].get_child_windows = function() return {} end
    ws[1].click_at = function(self, px, py)
      W.clicked = (W.clicked or 0) + 1
      local idx = (px >= 150 and px < 250 and 0) or (px >= 300 and px < 400 and 1) or (px >= 450 and px < 550 and 2) or nil
      for _, x in ipairs(W.list) do if x.index == idx then W.selname = x.name end end
      return true
    end
  end
  return ws
end
local wp0 = core.input.call_wndproc
core.input.call_wndproc = function(msg, wp, lp)
  if msg == 0x0100 and wp == 0x0D and W.box == "pick" then on_packet_send(PKT(0x0079, { 0, W.selname })) end
  return wp0(msg, wp, lp)
end""")
g.run(30)
check(list(g.W.logins.values()) == ["Treazaibi"] and not list(g.W.front.values()) and not list(g.W.sw.values()) and g.W.clicked == 1
      and any("clicked at place 1" in m for m in g.logs()) and any("the game logs in Treazaibi" in m for m in g.logs()),
      f"SLOT_POS set: the first character is picked by clicking its place, no Violet login call ({list(g.W.logins.values())})")
ns["SRC"] = SRC_CLICK
# names from the server's list (cmd.newName): used first; one the game refuses goes back to the server (name_taken), then the next
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "charName": None, "target": 15, "newName": "Baddauv"})
g.lua.execute("W.stage = 1; W.reject = 0" + UI)
g.run(40)
made = [b for b in g.bodies() if b.get("event") == "char_created"]
check(g.W.made is not None and g.W.made["name"] == "Baddauv" and made and made[0]["charName"] == "Baddauv",
      "the server's name (newName) is the one the character gets")
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "charName": None, "target": 15, "newName": "Baedra"})
g.lua.execute("W.stage = 1; W.reject = 1" + UI)
g.run(60)
taken = [b for b in g.bodies() if b.get("event") == "name_taken"]
check(len(taken) == 1 and taken[0]["name"] == "Baedra" and g.W.made is not None and g.W.made["name"] != "Baedra",
      f"a server name the game refuses is sent back once (name_taken), then another name ({[t['name'] for t in taken]}, made {g.W.made and g.W.made['name']})")
raise SystemExit(0 if ns["ok_all"] else 1)
