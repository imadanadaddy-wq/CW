"""집결 (gather) in the real controller script against a fake Violet: channel change then one rush, a rejected change_channel is
tried again slowly and reported, no_route is reported, the tower ignores the command. Needs `pip install lupa`.
Run: python tests/farm/run_gather_lua.py"""
import json, os
from lupa.lua51 import LuaRuntime
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = open(os.path.join(ROOT, "lua", "farm_controller.lua"), encoding="utf-8").read().replace("local PC_ID         = 0", "local PC_ID         = 1", 1).replace("PASTE_PROXYCHECK_TOKEN", "tok")
CH, MAP, GID = 38, 123456789, 1700000000000          # the map id is only a number here: nothing in the script knows any map
GATHER = {"action": "gather", "channel": CH, "map": MAP, "id": GID}
LEVEL = {"action": "level", "needCreate": False, "class": "Hero", "profile": "Hero", "charName": "Kim", "target": 15}
ok_all = True

FAKE = r"""
function setup(src, role)
  W = { clock = 0, ch = 1, map = 100, stage = 2, evading = false, cc = {}, cc_ok = true, rushes = {}, stops = 0, bodies = {},
        rs = { rushing = false, action = "idle", elapsed = 0 }, terminated = false, logs = {}, profile = "Hero", switches = 0 }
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
  core.profiles = { list = function() return { { id = 1, name = "Hero" } } end, get_active = function() return { id = 1, name = W.profile } end,
                    switch = function() W.switches = W.switches + 1 return true end }
  core.object_manager = {
    get_local_player = function() return { is_valid = function() return true end, get_name = function() return "Kim" end, get_level = function() return 7 end } end,
    get_current_map = function() return { is_valid = function() return true end, get_id = function() return W.map end } end }
  core.game_profiles = { get_current = function() return { id = 100, name = "user0@mail.com" } end, list = function() return {} end, proxies = function() return {} end, get = function() return nil end }
  -- the documented calls the gather code uses
  function core.get_channel_id() return W.ch end
  function core.is_evading() return W.evading end
  function core.change_channel(n)
    W.cc[#W.cc + 1] = { t = W.clock, ch = n }
    if not W.cc_ok then return false end
    W.cc_to, W.cc_at = n, W.clock + (W.cc_ms or 2000)          -- the fake game is on the new channel a moment later
    return true
  end
  function core.get_active_sessions()
    return { { is_current = false, in_game = true, map_id = W.map, map_name = "somebody else" },
             { is_current = true, in_game = true, map_id = W.map_listed or W.map, map_name = W.map_name, channel_id = W.ch } }
  end
  core.rusher = {
    rush = function(m)
      W.rushes[#W.rushes + 1] = { t = W.clock, map = m }
      if W.route == "classic_no_route" then W.rs = { rushing = false, action = "idle", elapsed = 0, stop_reason = "no_route", last_destination = m }
      elseif W.route == "gms_no_route" then W.rs = { rushing = true, action = "no_route", destination = m, elapsed = 0 }
      else W.rs = { rushing = true, action = "moving", destination = m, elapsed = 0 }; W.rush_at = W.clock + (W.rush_ms or 4000) end
    end,
    stop = function() W.stops = W.stops + 1; W.rs = { rushing = false, action = "idle", elapsed = 0, stop_reason = "cancelled", last_destination = W.rs.destination } end,
    is_rushing = function() return W.rs.rushing end,
    get_status = function() return W.rs end,
  }
  _G.core = core
  loadstring(src, "ctl")()
end
function step(ms, answer)
  W.clock = W.clock + ms
  if W.cc_at and W.clock >= W.cc_at then W.ch, W.cc_at = W.cc_to, nil end
  if W.rush_at and W.clock >= W.rush_at and W.rs.rushing and W.rs.action == "moving" then
    W.map, W.rush_at = W.rs.destination, nil
    W.rs = { rushing = false, action = "idle", elapsed = 0, stop_reason = "arrived", last_destination = W.map }
  end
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
    def __init__(self, role="worker"):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua.execute(FAKE)
        self.lua.globals().setup(SRC, role)
        self.W = self.lua.globals().W
        self.cmd = GATHER

    def run(self, seconds, tick_ms=100):
        ans = json.dumps({"cmd": self.cmd, "ops": []})
        for _ in range(int(seconds * 1000 / tick_ms)):
            self.lua.globals().step(tick_ms, ans)

    def calls(self, key):
        return [dict(x) for x in self.W[key].values()]

    def bodies(self):
        return [json.loads(b) for b in self.W.bodies.values()]

    def beats(self):
        return [b for b in self.bodies() if b.get("event") == "heartbeat"]

    def logs(self):
        return list(self.W.logs.values())


# ---- 1. channel change, then ONE rush, then arrived
g = Game()
g.W.map_name = "Kerning City"
g.W.cc_ms = 7000
g.run(1)
cc = g.calls("cc")
check(len(cc) == 1 and cc[0]["ch"] == CH and not g.calls("rushes"), "wrong channel: core.change_channel(38) is asked once, no rush before the channel is right")
g.run(6.5)
check(len(g.calls("cc")) == 1 and g.W.ch == CH, "the channel changed after one request (not one request per tick)")
g.run(1)
ru = g.calls("rushes")
check(len(ru) == 1 and ru[0]["map"] == MAP, "on the channel: core.rusher.rush(map) is called once")
g.run(2)
check(len(g.calls("rushes")) == 1 and g.W.rs.rushing, "while the rush runs the script only watches core.rusher.get_status(): no second rush")
g.run(12)
last = g.beats()[-1]
check(g.W.map == MAP and len(g.calls("rushes")) == 1 and len(g.calls("cc")) == 1 and g.W.stops == 0, "arrived: one channel change and one rush in total, nothing stopped")
check((last.get("ch"), last.get("map"), last.get("mapName"), last.get("charName")) == (CH, MAP, "Kerning City", "Kim"), "heartbeat carries channel, map id, map name (from the session list entry of this game) and character")
check(last.get("gather") == {"id": GID, "st": "arrived"}, "heartbeat reports the gather status: arrived")
states = [b["gather"]["st"] for b in g.beats() if b.get("gather")]
check("channel" in states and "moving" in states and states[-1] == "arrived", f"statuses went channel -> moving -> arrived ({sorted(set(states))})")
g.run(60)
check(len(g.calls("rushes")) == 1 and len(g.calls("cc")) == 1 and g.W.switches == 0, "standing there for a minute: no more calls, the settings profile is not touched")
hello = next(b for b in g.bodies() if "profiles" in b or "settingsList" in b)
check(hello.get("ctl") == 4 and hello.get("role") == "worker", "the hello tells the server this controller knows `gather` + `tradetest` (ctl 4) and its role")
# a stale list entry (another map) gives no name
g.W.map_listed = 5
g.run(6)
check("mapName" not in g.beats()[-1], "map name is left out when Violet's session list still shows another map")
# release: back to the normal command, gather state is gone
g.cmd = LEVEL
g.run(12)
check("gather" not in g.beats()[-1] and g.W.stops == 0 and len(g.calls("rushes")) == 1, "after release: no gather status, no rusher call")

# ---- 2. rejected change_channel: slow retries, capped, reported
g = Game()
g.W.cc_ok = False
g.run(200)
cc = g.calls("cc")
gaps = [b["t"] - a["t"] for a, b in zip(cc, cc[1:])]
check(len(cc) == 6, f"a rejected core.change_channel is tried again, 6 times at most (got {len(cc)})")
check(gaps and min(gaps) >= 15000 and max(gaps) <= 20200, f"never faster than every 15 s, with up to 5 s extra (gaps {min(gaps)}..{max(gaps)} ms)")
check(not g.calls("rushes"), "no rush while the channel is wrong")
last = g.beats()[-1]
check(last.get("gather") == {"id": GID, "st": "failed", "why": "channel_rejected"} and last.get("ch") == 1, "the failure reason is reported: channel_rejected")
early = [b["gather"] for b in g.beats() if b.get("gather")][0]
check(early == {"id": GID, "st": "channel", "why": "rejected"}, "before giving up it reports: changing channel, rejected")
g.run(120)
check(len(g.calls("cc")) == 6, "after the failure nothing more is asked")
# the dashboard starts a new gather: the worker tries again
g.cmd = dict(GATHER, id=GID + 1)
g.W.cc_ok = True
g.run(30)
check(len(g.calls("cc")) == 7 and g.W.map == MAP and g.beats()[-1]["gather"] == {"id": GID + 1, "st": "arrived"}, "a new gather start clears the failure: it changes channel, rushes and arrives")

# ---- 2b. rejected twice (e.g. in combat), then accepted
g = Game()
g.W.cc_ok = False
g.run(20)
g.W.cc_ok = True
g.run(40)
check(len(g.calls("cc")) in (2, 3) and g.W.ch == CH and g.W.map == MAP and len(g.calls("rushes")) == 1, "rejected first, accepted later: carries on to the map")

# ---- 2c. accepted but the channel never changes
g = Game()
g.lua.execute("local real = core.change_channel; core.change_channel = function(n) real(n); W.cc_at = nil; return true end")
g.run(200)
check(len(g.calls("cc")) == 6 and g.beats()[-1]["gather"]["why"] == "channel_not_changed", "channel change accepted but never done: reported as channel_not_changed after 6 tries")

# ---- 3. no route
g = Game()
g.W.ch = CH
g.W.route = "classic_no_route"
g.run(30)
check(len(g.calls("rushes")) == 1 and not g.calls("cc"), "already on the channel: no channel change, one rush")
check(g.beats()[-1].get("gather") == {"id": GID, "st": "failed", "why": "no_route"}, "Classic (rush ended, stop_reason no_route): failure no_route is reported")
g.run(120)
check(len(g.calls("rushes")) == 1 and g.W.stops == 0, "no_route: rush is not called again")
g = Game()
g.W.ch = CH
g.W.route = "gms_no_route"
g.run(30)
check(len(g.calls("rushes")) == 1 and g.W.stops == 1 and g.beats()[-1]["gather"] == {"id": GID, "st": "failed", "why": "no_route"},
      "GMS (rusher stays active with action no_route): it is stopped once and no_route is reported")

# ---- 3b. the rush is cancelled by something else every time: three tries, then a failure
g = Game()
g.W.ch = CH
g.lua.execute("local real = core.rusher.rush; core.rusher.rush = function(m) real(m); W.rush_at = nil; W.rs = { rushing = false, action = 'idle', elapsed = 0, stop_reason = 'cancelled', last_destination = m } end")
g.run(200)
ru = g.calls("rushes")
check(len(ru) == 3 and min(b["t"] - a["t"] for a, b in zip(ru, ru[1:])) >= 15000 and g.beats()[-1]["gather"]["why"] == "rush_cancelled",
      "a rush that keeps ending early: 3 rushes at most, 15 s apart, then failure rush_cancelled")

# ---- 4. evasion: no move is asked while core.is_evading() is true
g = Game()
g.W.evading = True
g.run(40)
check(not g.calls("cc") and not g.calls("rushes") and g.beats()[-1]["gather"] == {"id": GID, "st": "wait", "why": "evading"}, "evading: neither change_channel nor rush is called, status says why")
g.W.evading = False
g.run(30)
check(len(g.calls("cc")) == 1 and g.W.map == MAP, "evasion over: the worker goes")

# ---- 5. not in the field: wait
g = Game()
g.W.stage = 6
g.run(40)
check(not g.calls("cc") and not g.calls("rushes") and all("ch" not in b and "map" not in b for b in g.bodies()), "stage LOADING: nothing is called and no position is sent")
g.W.stage = 2
g.run(30)
check(g.W.map == MAP, "back in the field: the worker goes")

# ---- 6. released on the way: only the rush this script started is stopped
g = Game()
g.W.ch = CH
g.W.rush_ms = 600000
g.run(8)
check(len(g.calls("rushes")) == 1 and g.W.rs.rushing, "(rush under way)")
g.cmd = LEVEL
g.run(12)
check(g.W.stops == 1 and len(g.calls("rushes")) == 1, "release while moving: the rush is stopped once, nothing else")
g = Game()
g.cmd = LEVEL
g.lua.execute("W.rs = { rushing = true, action = 'moving', destination = 777, elapsed = 3 }")
g.run(20)
check(g.W.stops == 0 and not g.calls("rushes") and not g.calls("cc"), "without a gather command the script never touches the rusher or the channel")

# ---- 7. the tower ignores gather
g = Game("tower")
g.run(120)
check(not g.calls("cc") and not g.calls("rushes") and g.W.stops == 0 and not g.W.terminated, "ROLE=tower: a gather command changes nothing (no channel change, no rush)")
check(all("gather" not in b for b in g.bodies()) and len(g.beats()) > 5, "ROLE=tower: sends no gather status")
check(all(b.get("role") == "tower" for b in g.bodies()) and all(b.get("ch") == 1 and b.get("map") == 100 for b in g.beats()), "ROLE=tower: says role=tower and sends its own channel + map (집결 can follow it)")

# ---- nothing secret or noisy in the log
g = Game()
g.run(30)
text = "\n".join(g.logs())
check("tok" not in text and "ERR" not in text and text.count("[farm] gather: ") == 2, "controller log: one line per request (channel, rush), no error, no token")
raise SystemExit(0 if ok_all else 1)
