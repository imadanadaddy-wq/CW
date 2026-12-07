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
raise SystemExit(0 if ns["ok_all"] else 1)
