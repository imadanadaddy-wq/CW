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

# default: the character is made with the active profile, no switch before it (the job profile goes on afterwards)
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "charName": None, "target": 15})
g.lua.execute("W.stage = 1; W.created = {}; core.autochar.create = function(...) W.created[#W.created + 1] = 1; return true end")
g.run(12)
check(len(g.W.created) >= 1, "default: a missing job profile does not hold the creation back (the profile goes on after the character exists)")
ns["SRC"] = ns["SRC"].replace("local PROFILE_FIRST = false", "local PROFILE_FIRST = true", 1)     # the option under test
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
# no such settings profile: nothing is made, the dashboard is told
g = Game(cmd={"action": "level", "needCreate": True, "class": "궁수", "profile": "궁수", "charName": None, "target": 15})
g.lua.execute("W.stage = 1; W.created = {}; core.autochar.create = function(...) W.created[#W.created + 1] = 1; return true end")
g.run(12)
err = [b for b in g.bodies() if b.get("event") == "error"]
check(len(g.W.created) == 0 and err and err[0].get("code") == "profile_missing", "a missing job profile: no character is made, profile_missing is reported")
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
