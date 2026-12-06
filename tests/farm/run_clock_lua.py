"""The controller's timers must not depend on the game's update time: with core.get_update_time standing still (or going back) and
the wall clock running, hello and heartbeats go on. And when the only clock there is goes back, the timers restart.
Needs `pip install lupa`. Run: python tests/farm/run_clock_lua.py"""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
ns = {"__name__": "helper", "__file__": os.path.join(HERE, "run_tradetest_lua.py")}
exec(open(os.path.join(HERE, "run_tradetest_lua.py"), encoding="utf-8").read().split("# ---- 1. the normal run")[0], ns)
Game, check = ns["Game"], ns["check"]
ns["SRC"] = open(os.path.join(ROOT, "lua", "farm_worker.lua"), encoding="utf-8").read().replace("PASTE_PROXYCHECK_TOKEN", "tok")
IDLE = {"action": "idle", "reason": "hold"}

# 1. wall clock runs, game clock frozen at 5000
g = Game(cmd=IDLE)
g.lua.execute("W.wall = 1800000000000; local real = W; function core.get_update_time() return 5000 end; "
              "function core.get_system_time() W.wall = W.wall + 100; return { epoch = W.wall } end")
g.run(40)
hb = [b for b in g.bodies() if b.get("event") == "heartbeat"]
check(len(hb) >= 5, f"frozen game clock: heartbeats still go out on the wall clock ({len(hb)})")

# 2. only the game clock exists and it starts again from 0 after a while
g = Game(cmd=IDLE)
g.run(30)
n1 = len(g.bodies())
g.lua.execute("W.clock = 0")
g.run(30)
n2 = len(g.bodies())
check(n1 > 3 and n2 - n1 > 3, f"clock went back: the script keeps reporting ({n1} -> {n2})")
check(any("clock went back" in str(m) for m in g.W.logs.values()), "clock went back: said so in the console")
raise SystemExit(0 if ns["ok_all"] else 1)
