"""The generated role files in the real script against a fake Violet: lua/farm_worker.lua sends NO pc number (the server places it by the
account's seat) and talks to the fleet API; lua/farm_tower.lua sends its PC number and role tower and never follows commands.
Needs `pip install lupa`. Run: python tests/farm/run_role_files_lua.py"""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ns = {"__name__": "helper", "__file__": os.path.join(HERE, "run_tradetest_lua.py")}
exec(open(os.path.join(HERE, "run_tradetest_lua.py"), encoding="utf-8").read().split("# ---- 1. the normal run")[0], ns)   # the fake Violet + Game class
ns["FAKE"] = ns["FAKE"].replace("W.bodies[#W.bodies + 1] = body", "W.bodies[#W.bodies + 1] = body; W.urls = W.urls or {}; W.urls[#W.urls + 1] = url")
Game, check = ns["Game"], ns["check"]
ok = [True]


def load(role_file):
    return open(os.path.join(ROOT, "lua", role_file), encoding="utf-8").read().replace("PASTE_PROXYCHECK_TOKEN", "tok")


# the Game class reads the module-level SRC of the helper namespace
ns["SRC"] = load("farm_worker.lua")
g = Game(cmd={"action": "level", "needCreate": False, "class": "Hero", "profile": "Hero", "charName": "Kim", "target": 15})
g.run(70)
bodies = g.bodies()
urls = list(g.W.urls.values())
check(len(bodies) > 5 and all("pc" not in b for b in bodies), "farm_worker.lua: no request carries a pc number")
check(all(b.get("role") == "worker" and b.get("ctl") == 4 for b in bodies if b.get("event") == "heartbeat" or "profiles" in b), "farm_worker.lua: role worker, ctl 4 in hello and heartbeat")
check(all("/api/fleet/" in u for u in urls) and not any("/api/farm/" in u for u in urls), "farm_worker.lua: uses the fleet API (not the old single-client mode)")
check(any("profiles" in b for b in bodies), "farm_worker.lua: sends its hello with the profile list")
g = Game(cmd=ns["TT"])
g.run(15)
check(len(g.calls("put_item")) == 1 and len(g.calls("cancel")) == 1 and not g.calls("accept"), "farm_worker.lua: a tradetest command works there too (one put_item, cancel, no accept)")

ns["SRC"] = load("farm_tower.lua")
g = Game(role="worker", cmd={"action": "finish", "mode": "terminate", "reason": "not_seated"})   # (the helper replaces ROLE only when it finds the worker line: the tower file has none)
g.run(70)
bodies = g.bodies()
check(not g.W.terminated and not g.calls("request"), "farm_tower.lua: a finish command does not close the game")
check(len(bodies) > 5 and all(b.get("pc") == 1 and b.get("role") == "tower" for b in bodies), "farm_tower.lua: every request carries its PC number (1) and role tower")
raise SystemExit(0 if ns["ok_all"] and True else 1)
