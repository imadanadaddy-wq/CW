plugin = {
    name = "Farm Controller",
    version = "0.10.5",
    author = "VXNQR",
    description = "Account cycle controller: create char, job profile, level to target, WAIT, switch account. Reports to the local dashboard.",
    load = true,
}

-- ============================ CONFIG ============================
local SERVER        = "https://hcw.up.railway.app"        -- the CW dashboard (Railway); http://127.0.0.1:8787 when run locally
local TOKEN         = "PASTE_PROXYCHECK_TOKEN"            -- same value as the PROXYCHECK_TOKEN service variable
local PC_ID         = 0                                   -- 0 = old mode (one client switches accounts); 1, 2, 3 ... = fleet mode: this PC's number;
                                                         -- -1 = fleet mode without a number (worker files): the server finds the PC from the account's seat
local PARK_SLOT     = 6                                   -- Auto Login's "Character slot index" is kept on this EMPTY slot (raised past the account's character
                                                         -- count when needed): Auto Login only picks world + channel and then waits; the worker chooses the
                                                         -- character itself by name. So a relog (disconnect, timed logout) never lands on an old character.
local LOGIN_BY_CLICKS = true                             -- Classic World: log in by "Select a character" + Enter (core.login.switch_character does not get in)
local CREATE_MODE   = "click"                             -- "click": this script makes the character on the game's own creation screen (Create,
                                                         -- stats by job, name, CHECK, OK) with core.game_ui; "autochar": Violet's core.autochar.create()
                                                         -- (in Classic World it kept making characters until the slots were full)
-- stats per job: the main stat goes 4 -> 12, the second 4 -> 5, the other two stay 4 (sum 25). 0 STR, 1 DEX, 2 INT, 3 LUK
local STAT_PLAN     = { ["전사"] = { 0, 1 }, ["씨프"] = { 3, 1 }, ["어쌔신"] = { 3, 1 }, ["궁수"] = { 1, 0 } }
local HOME_PROFILE  = "워커"                              -- the settings profile for everything off the field (login screens, character creation, logout):
                                                         -- Auto Login on, no farming script. A logout goes out only from it, a moment after the switch, so
                                                         -- the farming script has stopped (a logout while it talked to an NPC took the game down, 21 run #2).
                                                         -- Not found: the profile the game was launched with; neither: the logout goes out as it is.
local SETTLE_MS     = 5000                               -- after the switch to that profile: this long before the logout
local SLOT_POS      = "337,392;468,386;654,377"          -- character select: where characters 1, 2, 3 stand, game screen "x,y;x,y;x,y" (Name
                                                         -- Check Click › 슬롯 위치 학습). Set: a character is picked by clicking it (click_at),
                                                         -- no Violet login call; empty: the old ways (to the front / switch_character)
local NAME_GAP_MS   = 2500                               -- between two name checks (a quicker one is answered 0x7C)
local PROFILE_GRACE_MS = 60000                            -- a job profile that cannot be found is waited for this long before the dashboard is told
local HEARTBEAT_MS  = 5000
local HELLO_MS      = 60000
local HTTP_TIMEOUT  = 15000
local RETRY_MS      = 10000
local ROLE          = "worker"                            -- "worker" = a farm session (follows the server's commands, closes when told).
                                                         -- "tower"  = the game that only reads/edits profiles for the dashboard: it NEVER follows
                                                         -- finish / switch / level / rest commands, so the server cannot close it. Set "tower" on the tower's script only.
local CTL           = 11                                  -- what this script can do, told to the server: 2 = knows the `update` op, 3 = also the `gather` action,
                                                         -- 4 = the tower reports its own position (집결 can follow it);
                                                         -- 5 = also the `dropxfer` action, x / y in the position, and a tower that picks up when told to;
                                                         -- 7 = reports its meso and its bag (보유 현황);
                                                         -- 8 = the bag report also counts the items the server lists by name, and says what
                                                         --     the documented fields tell about an equip (option lines, scrolls that worked);
                                                         -- 10 = also the `shopxfer` action (메소 이전: buy from the tower's FM shop)
                                                         -- 9 = Classic World: a character is created without a class (the job is the settings
                                                         --     profile's business); the trade-window test and the meso drop are gone (not possible)
local GATHER_RETRY_MS  = 15000                            -- 집결: a channel change / rush is asked again no sooner than this (+ up to GATHER_JITTER_MS)
local GATHER_JITTER_MS = 5000
local GATHER_CH_TRIES  = 6                                -- channel changes asked before the worker reports a failure
local GATHER_RUSH_TRIES = 3                               -- rushes asked before the worker reports a failure
-- ================================================================
-- Data sent to your own CW dashboard (user-approved workflow): account id/name, run state, level, char name,
-- class/profile/proxy NAMES. Fleet mode (PC_ID ~= 0) also sends the game profile list (id, name, running, proxy id) and the
-- proxy list (id, name, host, port). Never e-mail, password, proxy login or session id: Violet never exposes them. (The server may send passwords DOWN in a `create` / `proxy` op; they go only to core.game_profiles.create / create_proxy.)
-- A `delete` op (the site shows a PERMA ban on that profile) is carried out with core.game_profiles.delete, only when the profile of
-- that id still has the name the server named and no game runs from it.
-- An `update` op (dashboard: 관리 > 기존 프로필) changes an existing profile's name / proxy / settings profile with
-- core.game_profiles.update, only the fields that differ, only when the profile of that id still has the name the server saw and no
-- game runs from it. For that the hello also lists each profile's game and settings profile id, each proxy's managed flag and the
-- settings profiles with their ids (all from core.game_profiles.list / proxies and core.profiles.list).
-- A game in the field also sends its channel number, map id and, when Violet's session list names it, the map name
-- (core.get_channel_id, map:get_id, core.get_active_sessions); the tower also says role = "tower" (집결 can follow it).
-- 보유 현황: a game in the field also sends its meso (player:get_meso) with every report, and the part of its bag the dashboard
-- counts, added up by item id (core.inventory.get_all_items: id, count, name; slots do not matter): the items named "Scroll" and
-- the ids / names the server asks for. Sent when those counts changed or the server asks. Nothing else of the bag is sent.
-- Command `gather` (dashboard: 집결): go to the given channel (core.change_channel) and map (core.rusher.rush); nothing else is changed, no other auto is touched.
-- Command `dropxfer` (dashboard: 드롭 이전): walk to the tower's spot and drop the named items (core.inventory.change_slot_position to
-- slot 0) until none is left; the tower picks them up (core.input.loot). Nothing is dropped while map:get_players() shows a character
-- that is not one of the dashboard's own games. Items only: the SDK has no function that drops meso. No packet is built or sent by this script.
-- Command `shopxfer` (dashboard: 메소 이전): enter the tower's FM shop and buy (core.player_shop) until only `keep` meso is left.
-- Character creation (Classic World): core.autochar.create() without a class; the job the server chose only picks the settings profile.
-- 21 run: when the server names quest ids, each heartbeat says their state (core.quester.get_quest_state), nothing else about quests.
local FLEET = PC_ID ~= 0
local PC_SEND = PC_ID >= 1 and PC_ID or nil               -- the number the server is told (nil: it works the PC out itself)
local API   = FLEET and "/api/fleet" or "/api/farm"

---------------------------------------------------------------- JSON (Luau has no built-in JSON)
local json = {}

local function utf8enc(cp)
    if cp < 0x80 then return string.char(cp) end
    if cp < 0x800 then return string.char(0xC0 + math.floor(cp / 64), 0x80 + cp % 64) end
    return string.char(0xE0 + math.floor(cp / 4096), 0x80 + math.floor(cp / 64) % 64, 0x80 + cp % 64)
end

local ESC = { ['"'] = '\\"', ['\\'] = '\\\\', ['\n'] = '\\n', ['\r'] = '\\r', ['\t'] = '\\t' }
local function enc_str(s)
    return '"' .. (string.gsub(s, '[%c"\\]', function(c) return ESC[c] or string.format("\\u%04x", string.byte(c)) end)) .. '"'
end

local function enc(v)
    local t = type(v)
    if t == "nil" then return "null" end
    if t == "boolean" then return v and "true" or "false" end
    if t == "number" then
        if v ~= v or v == math.huge or v == -math.huge then return "null" end
        if v == math.floor(v) and math.abs(v) < 1e15 then return string.format("%d", v) end
        return string.format("%.14g", v)
    end
    if t == "string" then return enc_str(v) end
    if t == "table" then
        local n = #v
        if n > 0 or next(v) == nil then
            local parts = {}
            for i = 1, n do parts[i] = enc(v[i]) end
            return "[" .. table.concat(parts, ",") .. "]"
        end
        local parts = {}
        for k, val in pairs(v) do parts[#parts + 1] = enc_str(tostring(k)) .. ":" .. enc(val) end
        return "{" .. table.concat(parts, ",") .. "}"
    end
    return "null"
end
json.encode = enc

local function skip(s, i) return string.find(s, "[^ \n\r\t]", i) or (#s + 1) end
local parse

local function parse_string(s, i)
    local out, j = {}, i + 1
    while true do
        local c = string.sub(s, j, j)
        if c == "" then error("json: unterminated string") end
        if c == '"' then return table.concat(out), j + 1 end
        if c == "\\" then
            local n = string.sub(s, j + 1, j + 1)
            if n == "u" then
                out[#out + 1] = utf8enc(tonumber(string.sub(s, j + 2, j + 5), 16) or 63)
                j = j + 6
            else
                local map = { b = "\b", f = "\f", n = "\n", r = "\r", t = "\t" }
                out[#out + 1] = map[n] or n
                j = j + 2
            end
        else
            out[#out + 1] = c
            j = j + 1
        end
    end
end

parse = function(s, i)
    i = skip(s, i)
    local c = string.sub(s, i, i)
    if c == "{" then
        local obj = {}
        i = skip(s, i + 1)
        if string.sub(s, i, i) == "}" then return obj, i + 1 end
        while true do
            i = skip(s, i)
            local key
            key, i = parse_string(s, i)
            i = skip(s, i)
            if string.sub(s, i, i) ~= ":" then error("json: expected ':'") end
            local val
            val, i = parse(s, i + 1)
            obj[key] = val
            i = skip(s, i)
            local d = string.sub(s, i, i)
            if d == "}" then return obj, i + 1 end
            if d ~= "," then error("json: expected ',' or '}'") end
            i = i + 1
        end
    elseif c == "[" then
        local arr = {}
        i = skip(s, i + 1)
        if string.sub(s, i, i) == "]" then return arr, i + 1 end
        while true do
            local val
            val, i = parse(s, i)
            arr[#arr + 1] = val
            i = skip(s, i)
            local d = string.sub(s, i, i)
            if d == "]" then return arr, i + 1 end
            if d ~= "," then error("json: expected ',' or ']'") end
            i = i + 1
        end
    elseif c == '"' then
        return parse_string(s, i)
    elseif string.sub(s, i, i + 3) == "true" then return true, i + 4
    elseif string.sub(s, i, i + 4) == "false" then return false, i + 5
    elseif string.sub(s, i, i + 3) == "null" then return nil, i + 4
    else
        local num = string.match(s, "^-?%d+%.?%d*[eE]?[+-]?%d*", i)
        if not num or num == "" then error("json: unexpected character at " .. i) end
        return tonumber(num), i + #num
    end
end
json.decode = function(s) local v = parse(s, 1); return v end

---------------------------------------------------------------- state
local st = {
    account = nil,        -- { id, name } of the account this client runs
    accounts = nil,
    cmd = nil,            -- latest command from the server
    inflight = false, inflight_at = 0,
    inv_ids = {}, inv_ids_sig = "",        -- 보유 현황: item ids the server wants counted besides the scrolls (from its reply)
    inv_names = {}, inv_names_sig = "",    -- ... and item names (lowercase) it wants counted while their id is not known yet
    inv_checked = -1e9, inv_sent = -1e9, inv_sig = nil, inv_want = false,   -- 보유 현황: when the bag was last looked at / sent, what was sent, the server asked for it
    sent_hello = false, last_hello = -1e9, last_hb = -1e9,
    due = {},             -- throttle timestamps by key
    create_state = nil,   -- nil | "started" | "reported"
    created_name = nil,
    profile_reported = nil,
    finishing = false,
    sw_sent = nil, sw_sent_at = 0, proxy_req = nil,
    stage_names = nil,
    last_logged = {},
    last_cmd_key = "",
    ops = {}, op_cur = nil, outbox = {},   -- fleet mode: launch requests from the server, results waiting to be reported
    rehello_at = nil,                      -- after `update` ops: send the profile list again soon, so the server can check the outcome
    g_ch_last = -1e9, g_rush_last = -1e9,  -- when this script last asked for a channel change / a rush (kept across gather commands)
    g = nil,                               -- 집결 in progress: { id, ch, map, state, why, ch_tries, ch_next, rush_tries, rush_at, failed }
    x = nil,                               -- drop transfer in progress: { id, state, why, n, drops, tx, total0, done }
    loot_until = 0,                        -- tower: pick up what lies nearby until then (set by the server's reply while a drop transfer runs)
    wrong = {},                            -- character (lower case) -> logins that landed on another character (the next try uses the next way)
    pk = {},                               -- what the game sent / got at the login screens (read only, never sent or blocked): name_check
                                           -- {name, code, t} (in 0x0013), check_sent {name, t} (out 0x0081), create_sent {name, st, t} (out
                                           -- 0x008A), created_t (in 0x0014), login {name, t} (out 0x0079). Opcodes from Name Check Click 3.8
    ways = {},                             -- character (lower case) -> the ways to select it at character select, in the order they are tried
}

-- Script timers run on the WALL clock (core.get_system_time().epoch, ms). The game's own update time (core.get_update_time) is not
-- safe for this: when it stands still or starts again lower (map change, reconnect, a game that is not updating), every "x ms since"
-- check stays false and the script goes silent: no hello, no heartbeat, no log line. Read once per tick (see tick), reused in between.
local function read_clock()
    if type(core.get_system_time) == "function" then
        local ok, t = pcall(core.get_system_time)
        if ok and type(t) == "table" and type(t.epoch) == "number" then return t.epoch end
    end
    return core.get_update_time()
end

local clock_t = nil
local function now_ms()
    if clock_t == nil then clock_t = read_clock() end
    return clock_t
end

local function log(msg) core.log("[farm] " .. msg) end

local function log_once(key, msg, gap)
    local t = now_ms()
    if not st.last_logged[key] or t - st.last_logged[key] >= (gap or 30000) then
        st.last_logged[key] = t
        core.log_error("[farm] " .. msg)
    end
end

local function due(key, ms)
    local t = now_ms()
    if st.due[key] and t - st.due[key] < ms then return false end
    st.due[key] = t
    return true
end

local function stage_name(stage)
    if not st.stage_names then
        st.stage_names = {}
        for k, v in pairs(core.stage) do st.stage_names[v] = k end
    end
    return st.stage_names[stage] or tostring(stage)
end

local function same_name(a, b)
    return a ~= nil and b ~= nil and string.lower(tostring(a)) == string.lower(tostring(b))
end

---------------------------------------------------------------- network
local function queue_op(op)
    if type(op) ~= "table" then return end
    if op.op == "create" then          -- server-issued profile creation; the password is only ever passed to core.game_profiles
        if type(op.login) ~= "string" or type(op.email) ~= "string" or type(op.password) ~= "string" then return end
        if st.op_cur and st.op_cur.login == op.login then return end
        for _, q in ipairs(st.ops) do
            if q.login == op.login then return end
        end
        if #st.ops < 20 then
            st.ops[#st.ops + 1] = { op = "create", login = op.login, email = op.email, password = op.password, name = op.name, proxy = op.proxy, settings = op.settings }
        end
        return
    end
    if op.op == "proxy" then           -- the dashboard replaced a group's proxy: put the new one on an existing profile
        if type(op.login) ~= "string" or type(op.proxy) ~= "table" or op.profile == nil then return end
        if st.op_cur and st.op_cur.op == "proxy" and st.op_cur.login == op.login then return end
        for _, q in ipairs(st.ops) do
            if q.op == "proxy" and q.login == op.login then return end
        end
        if #st.ops < 20 then
            st.ops[#st.ops + 1] = { op = "proxy", login = op.login, profile = op.profile, proxy = op.proxy }
        end
        return
    end
    if op.op == "delete" then          -- the site shows a PERMA ban on this profile: the dashboard asks to delete it (never a running one)
        if type(op.login) ~= "string" or type(op.profile) ~= "number" or type(op.name) ~= "string" then return end
        if st.op_cur and st.op_cur.op == "delete" and st.op_cur.profile == op.profile then return end
        for _, q in ipairs(st.ops) do
            if q.op == "delete" and q.profile == op.profile then return end
        end
        if #st.ops < 20 then
            st.ops[#st.ops + 1] = { op = "delete", login = op.login, profile = op.profile, name = op.name }
        end
        return
    end
    if op.op == "update" then          -- the dashboard changes an existing profile: name / proxy / settings profile (no secrets in it)
        if type(op.id) ~= "number" or type(op.profile) ~= "number" or type(op.expect) ~= "string" then return end
        local ch, n = {}, 0
        if type(op.name) == "string" then ch.name = op.name; n = n + 1 end
        if type(op.proxyId) == "number" then ch.proxy_id = op.proxyId; n = n + 1 end
        if type(op.settingsId) == "number" then ch.settings_profile_id = op.settingsId; n = n + 1 end
        if n == 0 then return end
        if st.op_cur and st.op_cur.op == "update" and st.op_cur.profile == op.profile then return end
        for _, q in ipairs(st.ops) do
            if q.op == "update" and q.profile == op.profile then return end
        end
        if #st.ops < 20 then
            st.ops[#st.ops + 1] = { op = "update", id = op.id, profile = op.profile, expect = op.expect, changes = ch,
                                    after = type(op.after) == "string" and op.after or nil }
        end
        return
    end
    if op.op ~= "launch" or not op.profile then return end
    if st.op_cur and st.op_cur.profile == op.profile then return end
    for _, q in ipairs(st.ops) do
        if q.profile == op.profile then return end
    end
    if #st.ops < 20 then
        st.ops[#st.ops + 1] = { op = op.op, profile = op.profile, proxyId = op.proxyId }
        log("launch op received: profile " .. tostring(op.profile))
    end
end

local function post(path, body)
    local t = now_ms()
    if st.inflight and t - st.inflight_at < HTTP_TIMEOUT then return false end
    st.inflight, st.inflight_at = true, t
    core.http.post(SERVER .. path, json.encode(body), "application/json", { ["Authorization"] = "Bearer " .. TOKEN }, function(resp)
        st.inflight = false
        if resp.status ~= 200 then
            log_once("http", "server answered " .. tostring(resp.status) .. " " .. string.sub(tostring(resp.body), 1, 120))
            return
        end
        local ok, data = pcall(json.decode, resp.body)
        if ok and type(data) == "table" and type(data.cmd) == "table" then
            st.cmd = data.cmd
            local key = tostring(data.cmd.action) .. ":" .. tostring(data.cmd.charName) .. ":" .. tostring(data.cmd.to and data.cmd.to.id)
            if data.cmd.action == "gather" then key = "gather:ch" .. tostring(data.cmd.channel) .. ":map" .. tostring(data.cmd.map) end
            if key ~= st.last_cmd_key then
                st.last_cmd_key = key
                log("command: " .. key)
            end
        elseif not ok then
            log_once("json", "bad server reply: " .. tostring(data))
        end
        if ok and type(data) == "table" and type(data.ops) == "table" then
            for _, op in ipairs(data.ops) do queue_op(op) end
        end
        if ok and ROLE == "tower" and type(data) == "table" and data.loot == true then st.loot_until = now_ms() + 15000 end
        if ok and type(data) == "table" and data.wantInv == true then st.inv_want = true end      -- 보유 현황: the server has no bag of this game
        if ok and type(data) == "table" and type(data.invIds) == "table" then                    -- ... and these ids are counted besides the scrolls
            local ids, parts = {}, {}
            for _, v in ipairs(data.invIds) do
                if type(v) == "number" and not ids[v] then ids[v] = true; parts[#parts + 1] = tostring(v) end
            end
            table.sort(parts)
            local sig = table.concat(parts, ",")
            if sig ~= st.inv_ids_sig then st.inv_ids, st.inv_ids_sig, st.inv_want = ids, sig, true end   -- the list changed: the bag is sent again
        end
        if ok and type(data) == "table" and type(data.invNames) == "table" then                  -- ... and these names (Pan Lid, Work Gloves ...)
            local names, parts = {}, {}
            for _, v in ipairs(data.invNames) do
                if type(v) == "string" and v ~= "" and #v <= 80 and not names[string.lower(v)] and #parts < 100 then
                    names[string.lower(v)] = true; parts[#parts + 1] = string.lower(v)
                end
            end
            table.sort(parts)
            local sig = table.concat(parts, "|")
            if sig ~= st.inv_names_sig then st.inv_names, st.inv_names_sig, st.inv_want = names, sig, true end
        end
    end)
    return true
end

local function identify()
    if FLEET then
        local p = core.game_profiles.get_current()      -- the launcher profile this game was started from
        if p then st.account = { id = p.id, name = p.name } end
        return
    end
    local list = core.login.get_accounts()
    if not list then return end
    st.accounts = list
    for _, a in ipairs(list) do
        if a.current then st.account = { id = a.id, name = a.name } end
    end
end

-- Where this worker stands: channel, map id, map name (only when Violet's own session list names the map we are on).
local function add_where(body, stage)
    if not FLEET or stage ~= core.stage.FIELD then return end
    local p = core.object_manager.get_local_player()
    if not p or not p:is_valid() then return end
    body.charName = p:get_name()
    if type(core.get_channel_id) == "function" then
        local ch = core.get_channel_id()
        if type(ch) == "number" then body.ch = ch end
    end
    local map = type(core.object_manager.get_current_map) == "function" and core.object_manager.get_current_map() or nil
    if map and map:is_valid() then body.map = map:get_id() end
    if type(p.get_position) == "function" then
        local ok, pos = pcall(p.get_position, p)
        if ok and type(pos) == "table" and type(pos.x) == "number" and type(pos.y) == "number" then body.x, body.y = math.floor(pos.x), math.floor(pos.y) end
    end
    if body.map and type(core.get_active_sessions) == "function" then
        local list = core.get_active_sessions()
        for _, s in ipairs(type(list) == "table" and list or {}) do
            if s.is_current and s.map_id == body.map and type(s.map_name) == "string" then body.mapName = s.map_name end
        end
    end
end

-- 보유 현황: meso with every report in the field; the counted part of the bag (scrolls + the ids the server named), added up by
-- item id, when it changed (looked at once a minute), when the server asks, and at least every ten minutes. Potions, ores and
-- everything else stay out, so ordinary hunting changes nothing here. Returns the signature when the bag is in this report.
local INV_LOOK_MS, INV_RESEND_MS, INV_MAX_IDS = 60000, 600000, 400
-- What the documented item fields say about ONE equip: its option lines (`potentials`, up to 7 strings) and how many scrolls worked
-- on it (`current_upgrade_count`). The SDK's bag item has no stat fields (STR, critical damage ...), so a bonus that is not in
-- these two cannot be seen from the bag. "" for anything that is not an equip or has neither.
local function equip_note(it)
    if it.tab_id ~= 1 then return "" end
    local parts = {}
    if type(it.potentials) == "table" then
        for i = 1, 7 do
            local line = it.potentials[i]
            if type(line) == "string" and line ~= "" then parts[#parts + 1] = string.sub(line, 1, 40) end
        end
    end
    local up = it.current_upgrade_count
    if type(up) == "number" and up >= 1 and up < 100 then parts[#parts + 1] = "+" .. tostring(math.floor(up)) end
    return table.concat(parts, " / ")
end
local function add_wealth(body, stage)
    if not FLEET or stage ~= core.stage.FIELD then return nil end
    local p = core.object_manager.get_local_player()
    if not p or not p:is_valid() then return nil end
    if type(p.get_meso) == "function" then
        local ok, m = pcall(p.get_meso, p)
        if ok and type(m) == "number" then body.meso = m end
    end
    local t = now_ms()
    if not st.inv_want and t - st.inv_checked < INV_LOOK_MS then return nil end
    st.inv_checked = t
    if type(core.inventory) ~= "table" or type(core.inventory.get_all_items) ~= "function" then return nil end
    local ok, list = pcall(core.inventory.get_all_items)
    if not ok or type(list) ~= "table" then return nil end
    local by, order = {}, {}
    for _, it in ipairs(list) do
        local nm = type(it) == "table" and type(it.name) == "string" and it.name or nil
        local low = nm and string.lower(nm) or nil
        if type(it) == "table" and type(it.id) == "number" and (st.inv_ids[it.id] or (low and (st.inv_names[low] or string.find(low, "scroll", 1, true)))) then
            local note = equip_note(it)
            local key = tostring(it.id) .. "\1" .. note          -- equips of one id that differ in their options are counted apart
            local e = by[key]
            if not e and #order < INV_MAX_IDS then
                e = { id = it.id, n = 0, nm = nm and string.sub(nm, 1, 80) or nil, o = note ~= "" and note or nil }
                by[key] = e
                order[#order + 1] = e
            end
            if e then e.n = e.n + (type(it.count) == "number" and it.count > 0 and it.count or 1) end
        end
    end
    table.sort(order, function(a, b) if a.id ~= b.id then return a.id < b.id end; return (a.o or "") < (b.o or "") end)
    local parts = {}
    for i, e in ipairs(order) do parts[i] = tostring(e.id) .. ":" .. tostring(e.n) .. (e.o and ("(" .. e.o .. ")") or "") end
    local sig = table.concat(parts, ",")
    if st.inv_want or sig ~= st.inv_sig or t - st.inv_sent >= INV_RESEND_MS then
        body.inv = order
        return sig
    end
    return nil
end

-- A profile past the 512 cut of core.game_profiles.list(): core.login.get_accounts() still names it. Only id, name and running are
-- known (proxy / settings unknown, so an update sends what was asked).
local function extra_profile(id)
    for _, a in ipairs(core.login.get_accounts() or {}) do
        if a.id == id then return { id = a.id, name = a.name, running = a.running, extra = true } end
    end
    return nil
end

local function send_hello(stage)
    if FLEET then
        local profs, proxies, settings = nil, nil, {}
        local plist, xlist = core.game_profiles.list(), core.game_profiles.proxies()   -- nil until Violet has sent them
        if plist then
            profs = {}
            for _, p in ipairs(plist) do profs[#profs + 1] = { id = p.id, name = p.name, running = p.running, proxyId = p.proxy_id, game = p.game, settingsId = p.settings_profile_id } end
        end
        if xlist then
            proxies = {}
            for _, p in ipairs(xlist) do proxies[#proxies + 1] = { id = p.id, name = p.name, ip = p.ip, port = p.port, managed = p.managed and true or nil } end
        end
        local slist = {}
        for _, p in ipairs(core.profiles.list() or {}) do
            settings[#settings + 1] = p.name
            slist[#slist + 1] = { id = p.id, name = p.name }
        end
        local cut = (plist and plist[1] and plist[1].truncated) and true or nil
        local extra = nil
        if cut and ROLE == "tower" then               -- the profiles past the 512 cut: this game's saved accounts list them (id, name, running)
            local listed = {}
            for _, p in ipairs(plist) do listed[p.id] = true end
            local acc = core.login.get_accounts()
            if acc then
                extra = {}
                for _, a in ipairs(acc) do
                    if a.id and not listed[a.id] then extra[#extra + 1] = { id = a.id, name = a.name, running = a.running and true or false } end
                end
            end
        end
        local body = {
            pc = PC_SEND, current = st.account.id, profiles = profs, proxies = proxies, settingsProfiles = settings, settingsList = slist,
            stage = stage_name(stage), ctl = CTL, role = ROLE,
            profilesCut = cut,   -- Violet cut the list (more than 512)
            profilesExtra = extra,
        }
        local player = (stage == core.stage.FIELD) and core.object_manager.get_local_player() or nil
        if player and player:is_valid() then body.level = player:get_level() end
        add_where(body, stage)
        return post(API .. "/hello", body)
    end
    local accounts, proxies, profiles = {}, {}, {}
    for _, a in ipairs(st.accounts or {}) do
        accounts[#accounts + 1] = { id = a.id, name = a.name, running = a.running, current = a.current }
    end
    local px = core.game_profiles.proxies()
    for _, p in ipairs(px or {}) do proxies[#proxies + 1] = { id = p.id, name = p.name } end
    for _, p in ipairs(core.profiles.list() or {}) do profiles[#profiles + 1] = p.name end
    local body = { current = st.account.id, accounts = accounts, proxies = proxies, profiles = profiles, stage = stage_name(stage) }
    local player = (stage == core.stage.FIELD) and core.object_manager.get_local_player() or nil
    if player and player:is_valid() then body.level = player:get_level() end
    return post(API .. "/hello", body)
end

local function send_heartbeat(stage)
    local body = { event = "heartbeat", account = st.account.id, stage = stage_name(stage), pc = FLEET and PC_SEND or nil, ctl = FLEET and CTL or nil, role = FLEET and ROLE or nil }
    if stage == core.stage.FIELD then
        local p = core.object_manager.get_local_player()
        if p and p:is_valid() then
            body.level = p:get_level()
            body.charName = p:get_name()
        end
    end
    add_where(body, stage)
    local g = st.g
    if g and st.cmd and st.cmd.action == "gather" then body.gather = { id = g.id, st = g.state, why = g.why } end
    local x = st.x
    if x and st.cmd and (st.cmd.action == "dropxfer" or st.cmd.action == "shopxfer") then body.xfer = { id = x.id, st = x.state, why = x.why, n = x.n, drops = x.drops } end
    -- 21 run: the quests the server named (cmd.quests) and their state now (core.quester.get_quest_state: 2 = completed); the run
    -- ends only at the target level with all of them completed. The quests themselves are the settings profile's job.
    local c = st.cmd
    if stage == core.stage.FIELD and c and type(c.quests) == "table" and #c.quests > 0 and type(core.quester) == "table"
            and type(core.quester.get_quest_state) == "function" then
        local q = {}
        for i = 1, math.min(#c.quests, 10) do
            local id = c.quests[i]
            if type(id) == "number" then
                local ok, v = pcall(core.quester.get_quest_state, id)
                if ok and type(v) == "number" then q[tostring(id)] = v end
            end
        end
        body.quests = q
    end
    local sig = add_wealth(body, stage)
    local sent = post(API .. "/report", body)
    if sent and sig then st.inv_sig, st.inv_sent, st.inv_want = sig, now_ms(), false end
    return sent
end

local function report(tbl)
    tbl.account = st.account and st.account.id
    if FLEET then tbl.pc, tbl.ctl = PC_SEND, CTL end
    return post(API .. "/report", tbl)
end

local function report_error(code, msg)
    log_once("err_" .. code, code .. ": " .. msg, 15000)
    if due("report_err_" .. code, 15000) then
        report({ event = "error", code = code, msg = msg })
    end
end

local function finish_op(ok, err, msg)
    local o = st.op_cur
    st.op_cur = nil
    if o and o.op == "create" then
        local text = msg and tostring(msg):sub(1, 200) or nil
        if not ok then log_once("op", "create " .. tostring(o.login) .. " failed: " .. tostring(err), 5000) end
        o.password = nil
        if ok then log("created profile " .. tostring(o.name or o.login) .. " id=" .. tostring(o.new_id) .. " proxy_id=" .. tostring(o.proxy_id) .. " settings=" .. tostring(o.settings)) end
        st.outbox[#st.outbox + 1] = { event = "op_result", op = "create", login = o.login, ok = ok and true or false, profileId = o.new_id,
                                      error = (not ok) and tostring(err) or nil, message = (not ok) and text or nil }
        return
    end
    if o and o.op == "proxy" then
        local text = msg and tostring(msg):sub(1, 200) or nil
        if not ok then log_once("op", "proxy change for " .. tostring(o.login) .. " failed: " .. tostring(err), 5000) end
        if o.proxy then o.proxy.pw = nil end
        if ok then log("profile " .. tostring(o.profile) .. " now uses proxy id " .. tostring(o.proxy_id)) end
        st.outbox[#st.outbox + 1] = { event = "op_result", op = "proxy", login = o.login, ok = ok and true or false,
                                      error = (not ok) and tostring(err) or nil, message = (not ok) and text or nil }
        return
    end
    if o and o.op == "delete" then
        local text = msg and tostring(msg):sub(1, 200) or nil
        if ok then log("deleted profile " .. tostring(o.name) .. " id=" .. tostring(o.profile))
        else log_once("op", "delete of profile " .. tostring(o.name) .. " failed: " .. tostring(err), 5000) end
        st.outbox[#st.outbox + 1] = { event = "op_result", op = "delete", login = o.login, profile = o.profile, ok = ok and true or false,
                                      error = (not ok) and tostring(err) or nil, message = (not ok) and text or nil }
        return
    end
    if o and o.op == "update" then
        local text = msg and tostring(msg):sub(1, 200) or nil
        if ok then log("updated profile id=" .. tostring(o.profile))
        else log_once("op", "update of profile id=" .. tostring(o.profile) .. " failed: " .. tostring(err), 5000) end
        st.outbox[#st.outbox + 1] = { event = "op_result", op = "update", id = o.id, profile = o.profile, ok = ok and true or false,
                                      error = (not ok) and tostring(err) or nil, message = (not ok) and text or nil }
        st.rehello_at = now_ms() + 2000        -- Violet's list follows a change within about a second
        return
    end
    if o and ok then log("launch ok: profile " .. tostring(o.profile)) end
    if o and not ok then
        -- result.message is Violet's user-safe text (for a banned profile it may carry the reason); keep it short
        local text = msg and tostring(msg):sub(1, 300) or nil
        log_once("op", "launch of profile " .. tostring(o.profile) .. " failed: " .. tostring(err) .. (text and (" | " .. text) or ""), 5000)
        st.outbox[#st.outbox + 1] = { event = "op_result", op = o.op, profile = o.profile, ok = false, error = tostring(err), message = text }
    end
end

function on_game_profile_result(request_id, result)
    local o = st.op_cur
    if o and request_id == o.req then
        if not result.ok then return finish_op(false, result.error, result.message) end
        if o.op == "create" then
            if o.stage == "mkproxy" then
                o.stage, o.req, o.proxy_id = "mkprofile", nil, result.proxy_id   -- proxy exists now, create the profile with it
                log("created proxy " .. tostring(o.proxy and o.proxy.ip) .. ":" .. tostring(o.proxy and o.proxy.port) .. " id=" .. tostring(result.proxy_id))
            else
                o.new_id = result.profile_id
                finish_op(true)
            end
            return
        end
        if o.op == "delete" or o.op == "update" then return finish_op(true) end
        if o.op == "proxy" then
            if o.stage == "mkproxy" then
                o.stage, o.req, o.proxy_id = "setproxy", nil, result.proxy_id      -- proxy exists now, put it on the profile
            else
                finish_op(true)
            end
            return
        end
        if o.stage == "proxy" then
            o.stage, o.req, o.proxy_done = "start", nil, true      -- proxy is set, now launch
        else
            finish_op(true)
        end
        return
    end
    if request_id == st.proxy_req then
        st.proxy_req = nil
        if not result.ok then
            st.proxy_failed = tostring(result.error)
            log_once("proxy", "proxy assignment failed: " .. tostring(result.error))
        end
    end
end

---------------------------------------------------------------- actions
local RETRYABLE = {
    rate_limited = true, busy = true, already_launching = true, switching = true,
    pending = true, not_connected = true, launcher_offline = true,
}

local function do_finish(cmd)
    if st.finishing then return end
    st.finishing = true
    log((FLEET and "off shift (" .. tostring(cmd.reason) .. ")" or "all accounts processed") .. ", finish mode = " .. tostring(cmd.mode))
    if cmd.mode == "terminate" then
        core.terminate()
    elseif cmd.mode == "logout" then
        core.logout()
    end
end

local function do_switch(cmd)
    if not cmd.to then return end
    local to_id = tonumber(cmd.to.id) or cmd.to.id

    -- 1) proxy of the next account must be in place BEFORE it launches
    if cmd.proxyId then
        local prof = core.game_profiles.get(to_id)
        if prof and prof.proxy_id ~= cmd.proxyId then
            if st.proxy_failed then
                local why = st.proxy_failed
                st.proxy_failed = nil
                report({ event = "switch_failed", to = cmd.to.id, reason = "proxy:" .. why })
                return
            end
            if not st.proxy_req and due("proxy_update", 20000) then
                local req = core.game_profiles.update(to_id, { proxy_id = cmd.proxyId })
                if req then st.proxy_req = req end
            end
            return -- wait for the profile list to show the new proxy
        end
    end

    -- 2) switch account
    local s = core.login.get_account_switch_status()
    if st.sw_sent and s and (s.state == "pending" or s.state == "accepted") then return end
    if st.sw_sent and s and s.state == "refused" then
        st.sw_sent = nil
        if not RETRYABLE[s.reason] then
            report({ event = "switch_failed", to = cmd.to.id, reason = tostring(s.reason) })
        end
    end
    if st.sw_sent and now_ms() - st.sw_sent_at < 20000 then return end
    st.sw_sent = nil
    if not due("switch", 15000) then return end
    local ok, reason = core.login.switch_account(to_id)
    if ok then
        st.sw_sent, st.sw_sent_at = true, now_ms()
        log("switching to account " .. tostring(cmd.to.name))
    elseif not RETRYABLE[reason] then
        report({ event = "switch_failed", to = cmd.to.id, reason = tostring(reason) })
    end
end

local function ensure_char(name)
    local ss = core.login.get_switch_status()
    if ss and (ss.state == "logging_out" or ss.state == "selecting" or ss.state == "logging_in") then return end
    if not due("switch_char", RETRY_MS) then return end
    if ss and ss.state == "failed" then
        report_error("switch_character", "failed: " .. tostring(ss.reason))
    end
    local ok, why = core.login.switch_character(name)
    if not ok and why ~= "busy" then
        report_error("switch_character", "refused: " .. tostring(why))
    end
end

local function find_profile(name)
    for _, p in ipairs(core.profiles.list() or {}) do
        if same_name(p.name, name) then return p.name end
    end
    return nil
end

-- Keeps Auto Login's character slot on an empty slot. true = parked (or this Violet has no settings functions: nothing to wait for).
local function park_login_slot()
    if ROLE == "tower" or type(core.get_setting) ~= "function" or type(core.set_setting) ~= "function" then return true end
    local want = PARK_SLOT
    if st.char_count and st.char_count > want then want = st.char_count end      -- slots fill from 0: index >= count is empty
    if want > 50 then want = 50 end
    local ok, cur = pcall(core.get_setting, "autos.auto_login.char_index")
    if ok and cur == want then return true end
    if due("park", 3000) then
        local ok2, res = pcall(core.set_setting, "autos.auto_login.char_index", want)
        -- saved into the active profile too (that one key only): a game started fresh with this profile must not log an old character in
        local saved = ok2 and res and core.profiles.save and select(2, pcall(core.profiles.save, { keys = { "autos.auto_login.char_index" } }))
        log("Auto Login character slot -> " .. tostring(want) .. " (empty slot: the worker picks the character) " .. tostring(ok2 and res) ..
            ", saved in the profile " .. tostring(saved))
    end
    return false
end

-- The settings profile for the login screens and the logout (HOME_PROFILE, else the one the game was launched with); nil: none found.
local function home_profile()
    if HOME_PROFILE and HOME_PROFILE ~= "" then
        local p = find_profile(HOME_PROFILE)
        if p then return p end
    end
    local okc, gp = pcall(function() return core.game_profiles and core.game_profiles.get_current and core.game_profiles.get_current() end)
    local sid = okc and type(gp) == "table" and gp.settings_profile_id or nil
    if sid then
        for _, p in ipairs(core.profiles.list() or {}) do
            if p.id == sid then return p.name end
        end
    end
    return nil
end

local function on_profile(name)
    local ap = core.profiles.get_active()
    return ap ~= nil and same_name(ap.name, name)
end

-- Out of the field, the safe way: the home profile first (the farming script stops; this script restarts with it), SETTLE_MS on it,
-- Auto Login parked (and saved), then ONE logout; another only if the game is still in the field 20 s later.
local function safe_logout(why)
    local home = home_profile()
    if home and not on_profile(home) then
        st.home_seen = nil
        if due("home_sw", 15000) then
            local ok = core.profiles.switch(home)
            log("field: " .. why .. ": settings profile " .. home .. " first (the farming script stops before the logout) " .. tostring(ok))
        end
        return
    end
    if not home then
        log_once("no_home", "no '" .. tostring(HOME_PROFILE) .. "' settings profile: logging out with the farming script still on", 60000)
    else
        st.home_seen = st.home_seen or now_ms()
        if now_ms() - st.home_seen < SETTLE_MS then return end
    end
    if not park_login_slot() then return end
    if due("logout", 20000) then
        log("field: " .. why .. ": logging out")
        pcall(core.logout)
    end
end

-- true when the settings profile `want` is the active one. Otherwise switches to it (the script restarts with the profile: every
-- profile it uses needs Farm Worker on) or waits for it; a profile missing for PROFILE_GRACE_MS is reported (the server keeps the game open).
local function job_profile_ready(want)
    if not want or want == "" then return true end
    local ap = core.profiles.get_active()
    if ap and same_name(ap.name, want) then st.prof_missing_since = nil; return true end
    local exact = find_profile(want)
    if not exact then
        local t = now_ms()
        st.prof_missing_since = st.prof_missing_since or t
        if t - st.prof_missing_since >= PROFILE_GRACE_MS and #(core.profiles.list() or {}) > 0 then
            report_error("profile_missing", "settings profile '" .. want .. "' not found (waiting for it, nothing is made)")
        else
            log_once("prof_wait", "waiting for settings profile '" .. want .. "' to show up", 30000)
        end
        return false
    end
    st.prof_missing_since = nil
    if due("profile", 8000) then
        log("switching to settings profile " .. exact)
        core.profiles.switch(exact)
    end
    return false
end

local function create_flow(cmd)
    local status = core.autochar.get_status()
    if not status then
        report_error("autochar_missing", "Auto Char module not available")
        return
    end

    if st.create_state == nil then
        local r = status.request
        if r == "pending" or r == "finishing" or r == "created" then
            st.create_state = "started"      -- adopt a request that survived a script reload
        else
            -- Auto Char takes the stat target (and look) from the ACTIVE settings profile: the job's CREATION profile goes on first. After a
            -- run it is already on (switched in the field, before the logout); a brand-new account (워커 profile) switches here.
            if not job_profile_ready(cmd.createProfile or cmd.profile) then return end
            if not park_login_slot() then return end
            if status.enabled then                        -- the ambient checkbox of this profile would make characters by itself
                local okd = pcall(core.autochar.disable)
                log_once("ac_off", "Auto Char ambient mode was on: switched off (" .. tostring(okd) .. ")", 60000)
                return
            end
            local empty = core.login.get_empty_slot_count()
            if empty ~= nil and empty <= 0 then
                report_error("no_slot", "no empty character slot")
                return
            end
            -- Classic World: a new character is a Beginner, there is no class to pick. `class` is left out, so Violet's Auto Char
            -- uses what its own panel is set to; cmd.class is the server's job choice (= which settings profile plays the character).
            local ok, err = core.autochar.create()
            if ok then
                st.create_state = "started"
                log("creating character (job " .. tostring(cmd.class) .. ")")
            else
                report_error("create_failed", "create failed: " .. tostring(err))
            end
            return
        end
    end

    local r = status.request
    if st.create_state == "started" then
        if r == "created" then
            st.created_name = status.last_submitted_name
            st.create_state = "reported"
        elseif r == "rejected" then
            st.create_state = nil
            core.autochar.cancel()
            report_error("create_rejected", "name rejected, code " .. tostring(status.name and status.name.code))
            return
        end
    end
    if st.create_state == "reported" and st.created_name and due("created_report", 3000) then
        report({ event = "char_created", charName = st.created_name, class = cmd.class })
    end
end


---------------------------------------------------------------- typing the character name key by key (0.10.4)
-- At the start of every character creation the script asks the server for a typist (POST /api/fleet/typist, typists.json =
-- 난수.json: 300 recorded typists; the same account always gets the same one) and types the name with that typist's timing
-- (key gaps, hold times, the odd typo fixed with Backspace). TYPE_NAME = "keys" types; anything else pastes the name
-- (set_text) as before. Names with anything but letters and digits are pasted. No server reply: DEFAULT_TYPIST is used.
-- 0.10.5: each key goes to the name box with Violet's control:press_key(vk) (docs.violet.cx/game_ui: "presses and releases a
-- virtual-key code"), one key per typist key-down, instead of raw WM_KEYDOWN/WM_CHAR through call_wndproc (those did not reach
-- the box, so after TYPE_MAX_TRIES the script switched to pasting for good). Capitals: Shift is held with core.input.hold_key /
-- release_key around the key. A wrong result is cleared and typed again (up to TYPE_MAX_TRIES per name); only then is that one
-- name pasted. Typing is never switched off for later names.
local TYPE_NAME      = "keys"   -- "keys": type the name key by key with the rules; "paste": old set_text
local TYPE_TYPOS     = true     -- make (and fix with Backspace) typos at the typist's own rate
local TYPE_MAX_TRIES = 3        -- tries to type one name right; after that only this name is pasted
local TYPE_KEY_WAY   = "control" -- "control": box:press_key(vk) (Violet SDK, recommended); "wndproc": old WM_KEYDOWN/WM_CHAR
local TYPIST_PATH    = "/typist" -- under API (/api/fleet or /api/farm)
local TYPIST_WAIT_MS = 6000     -- how long the name step waits for the server's typist before using DEFAULT_TYPIST
local TYPIST_FIELDS  = { "base_iki", "hold", "hold_cv", "roll", "typo", "iki_cv", "pause_p", "pause_ms", "left", "right", "alt", "rep" }
-- used only when the server gives no typist (dataset averages of 난수.json)
local DEFAULT_TYPIST = { base_iki = 230, hold = 116, hold_cv = 0.2, roll = 0.235, typo = 0.045, iki_cv = 0.32,
    pause_p = 0.055, pause_ms = 800, left = 1.03, right = 0.99, alt = 0.98, rep = 0.95 }
-- json's own typist object -> short fields; returns nil when it is not a usable typist
local function typist_from(v)
    if type(v) ~= "table" then return nil end
    local p = {}
    if type(v.params) == "table" then
        local q, d = v.params, type(v.params.digraph_ratio) == "table" and v.params.digraph_ratio or {}
        p = { base_iki = v.base_mean_iki_ms, hold = q.mean_hold_ms, hold_cv = q.hold_cv, roll = q.rollover_target,
            typo = q.corrected_error_prob, iki_cv = q.iki_cv, pause_p = q.word_pause_prob, pause_ms = q.pause_median_ms,
            left = d.left_hand, right = d.right_hand, alt = d.alternation, rep = d.repetition }
    else
        for _, k in ipairs(TYPIST_FIELDS) do p[k] = v[k] end
    end
    local out, any = {}, false
    for _, k in ipairs(TYPIST_FIELDS) do
        if type(p[k]) == "number" and p[k] == p[k] and p[k] >= 0 then out[k] = p[k]; any = true end
    end
    if not any then return nil end
    if out.base_iki and (out.base_iki < 30 or out.base_iki > 3000) then out.base_iki = nil end
    if out.hold and (out.hold < 20 or out.hold > 1000) then out.hold = nil end
    out.id = type(v.id) == "number" and v.id or nil
    return out
end
local function typist_request()
    if not (core.http and core.http.post) or not st.account then return end
    local t = now_ms()
    if st.typist_req and st.typist_req.pending and t - st.typist_req.at < HTTP_TIMEOUT then return end
    local req = { pending = true, at = t }
    st.typist_req = req
    local body = { account = st.account.id, pc = FLEET and PC_SEND or nil, ctl = FLEET and CTL or nil, role = FLEET and ROLE or nil }
    local ok = pcall(core.http.post, SERVER .. API .. TYPIST_PATH, json.encode(body), "application/json",
        { ["Authorization"] = "Bearer " .. TOKEN }, function(resp)
            req.pending = false
            if type(resp) ~= "table" or resp.status ~= 200 then
                log_once("typist_http", "typist: server answered " .. tostring(type(resp) == "table" and resp.status) .. " (default typist is used)", 60000)
                return
            end
            local okj, data = pcall(json.decode, resp.body)
            local p = okj and type(data) == "table" and (typist_from(data.typist) or typist_from(data)) or nil
            if p then
                st.typist = p
                log("typist: " .. (p.id and ("#" .. tostring(p.id)) or "custom") .. " from the server (IKI " .. tostring(p.base_iki) .. " ms, hold " .. tostring(p.hold) .. " ms)")
            else
                log_once("typist_bad", "typist: the server reply has no typist (default typist is used)", 60000)
            end
        end)
    if not ok then req.pending = false end
end
-- true when the name step may go on (the typist came, or waiting is over)
local function typist_ready(t)
    local r = st.typist_req
    return not (r and r.pending and t - r.at < TYPIST_WAIT_MS)
end
local function pick_typist(cmd)
    local p = {}
    for k, v in pairs(DEFAULT_TYPIST) do p[k] = v end
    for k, v in pairs(st.typist or {}) do p[k] = v end
    local over = typist_from(cmd and cmd.typist)
    for k, v in pairs(over or {}) do p[k] = v end
    return p
end
local function randn()
    local u1 = math.random(); if u1 < 1e-9 then u1 = 1e-9 end
    return math.sqrt(-2 * math.log(u1)) * math.cos(2 * math.pi * math.random())
end
-- lognormal with the given mean and coefficient of variation
local function lognorm(mean, cv)
    local s2 = math.log(1 + cv * cv)
    return mean * math.exp(-s2 / 2 + math.sqrt(s2) * randn())
end
local function expo(mean) return -mean * math.log(1 - math.random() * 0.999999) end
local LEFT_KEYS = "qwertasdfgzxcvb12345"
local RIGHT_KEYS = "yuiophjklnm67890"
local function hand(ch)
    ch = string.lower(ch)
    if string.find(LEFT_KEYS, ch, 1, true) then return "L" end
    if string.find(RIGHT_KEYS, ch, 1, true) then return "R" end
    return nil
end
local function digraph(prev, ch)
    if not prev or prev == "BS" or ch == "BS" then return "other" end
    if string.lower(prev) == string.lower(ch) then return "rep" end
    local a, b = hand(prev), hand(ch)
    if not a or not b then return "other" end
    if a ~= b then return "alt" end
    return a == "L" and "left" or "right"
end
local SCAN = {
    q = 0x10, w = 0x11, e = 0x12, r = 0x13, t = 0x14, y = 0x15, u = 0x16, i = 0x17, o = 0x18, p = 0x19,
    a = 0x1E, s = 0x1F, d = 0x20, f = 0x21, g = 0x22, h = 0x23, j = 0x24, k = 0x25, l = 0x26,
    z = 0x2C, x = 0x2D, c = 0x2E, v = 0x2F, b = 0x30, n = 0x31, m = 0x32,
    ["1"] = 0x02, ["2"] = 0x03, ["3"] = 0x04, ["4"] = 0x05, ["5"] = 0x06, ["6"] = 0x07, ["7"] = 0x08, ["8"] = 0x09, ["9"] = 0x0A, ["0"] = 0x0B,
}
local ROWS = { "1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm" }
-- a key next to ch on a QWERTY board (substitution typo)
local function neighbour(ch)
    local lc = string.lower(ch)
    local cands = {}
    for r, row in ipairs(ROWS) do
        local c = string.find(row, lc, 1, true)
        if c then
            for dr = -1, 1 do
                local nr = ROWS[r + dr]
                if nr then
                    for dc = -1, 1 do
                        local k = string.sub(nr, c + dc, c + dc)
                        if k ~= "" and k ~= lc and not (dr ~= 0 and dc == 1) then cands[#cands + 1] = k end
                    end
                end
            end
        end
    end
    if #cands == 0 then return nil end
    local k = cands[math.random(#cands)]
    if ch ~= lc then k = string.upper(k) end
    return k
end
local function typable(s)
    return type(s) == "string" and s ~= "" and not string.find(s, "[^%w]")
end
-- The key strokes for one name: the right letters plus typos that are noticed after 0-2 more
-- characters, wiped with Backspace and typed again (json: "typo detection", "backspace timing").
local function plan_keys(text, p)
    local keys, i, n = {}, 1, #text
    local typo_left = TYPE_TYPOS and 2 or 0
    while i <= n do
        local ch = string.sub(text, i, i)
        local bad = typo_left > 0 and math.random() < (p.typo or 0) and neighbour(ch)
        if bad then
            typo_left = typo_left - 1
            keys[#keys + 1] = { ch = bad, typo = true }
            local more = math.min(math.floor(expo(1.0)), 2, n - i)
            for j = 1, more do keys[#keys + 1] = { ch = string.sub(text, i + j, i + j) } end
            for j = 0, more do keys[#keys + 1] = { ch = "BS", first = (j == 0) } end
        end
        keys[#keys + 1] = { ch = ch }
        i = i + 1
    end
    return keys
end
-- Timeline of key-down / key-up events in ms from the start (json: hold vs flight, digraph IKI,
-- rollover overlap ~30 ms up to 100 ms, thinking pauses at word starts, IKI cap 5000 ms).
local function plan_timeline(text, p)
    local keys = plan_keys(text, p)
    local ratio = { left = p.left or 1, right = p.right or 1, alt = p.alt or 1, rep = p.rep or 1, other = 1 }
    local press, prev = {}, nil
    local t = 250 + lognorm(350, 0.4)                       -- eyes to the box, hand to the keys
    if math.random() < (p.pause_p or 0.05) then t = t + lognorm(p.pause_ms or 700, 0.5) end
    for k, key in ipairs(keys) do
        if k > 1 then
            local iki
            if key.ch == "BS" then
                iki = p.base_iki * 0.75 * lognorm(1, p.iki_cv)
                if key.first then iki = iki + lognorm(300, 0.3) end
            else
                iki = p.base_iki * ratio[digraph(prev, key.ch)] * lognorm(1, p.iki_cv)
                -- letters -> digits is a new "word": the json's thinking pause can fall here
                if prev and prev ~= "BS" and string.find(key.ch, "%d") and not string.find(prev, "%d")
                    and math.random() < (p.pause_p or 0.05) then
                    iki = iki + lognorm(p.pause_ms or 700, 0.5)
                end
            end
            t = t + math.min(math.max(iki, 25), 5000)
        end
        press[k] = t
        prev = key.ch
    end
    local ev = {}
    local shift_down = false
    for k, key in ipairs(keys) do
        local hold = math.max(30, lognorm(p.hold * 0.85, p.hold_cv))
        local up = press[k] + hold
        -- rollover only when the next key comes while this one is still (nearly) down
        if press[k + 1] and press[k + 1] - press[k] < hold * 1.8 and math.random() < (p.roll or 0.25) * 2 then
            up = math.max(up, press[k + 1] + math.min(expo(30), 100))
        elseif press[k + 1] and up >= press[k + 1] then
            up = press[k + 1] - 5
        end
        local upper = key.ch ~= "BS" and string.find(key.ch, "%u") ~= nil
        if upper and not shift_down then
            ev[#ev + 1] = { at = press[k] - lognorm(90, 0.3), down = true, ch = "SHIFT" }
            shift_down = true
        end
        ev[#ev + 1] = { at = press[k], down = true, ch = key.ch }
        ev[#ev + 1] = { at = up, down = false, ch = key.ch }
        local next_upper = keys[k + 1] and keys[k + 1].ch ~= "BS" and string.find(keys[k + 1].ch, "%u") ~= nil
        if shift_down and not next_upper then
            ev[#ev + 1] = { at = up + lognorm(40, 0.4), down = false, ch = "SHIFT" }
            shift_down = false
        end
    end
    table.sort(ev, function(a, b) return a.at < b.at end)
    return ev, keys
end
local function key_msg(ch, down)
    local vk, scan, code
    if ch == "SHIFT" then vk, scan = 0x10, 0x2A
    elseif ch == "BS" then vk, scan, code = 0x08, 0x0E, 0x08
    else
        vk, scan, code = string.byte(string.upper(ch)), SCAN[string.lower(ch)] or 0, string.byte(ch)
    end
    local lp = 1 + scan * 65536
    if down then
        pcall(core.input.call_wndproc, 0x0100, vk, lp)                       -- WM_KEYDOWN
        if code then pcall(core.input.call_wndproc, 0x0102, code, lp) end    -- WM_CHAR
    else
        pcall(core.input.call_wndproc, 0x0101, vk, lp + 0xC0000000)          -- WM_KEYUP
    end
end
-- Violet SDK way: one key tap into the box (control:press_key); Shift held with core.input.hold_key while a capital goes in
local function shift_hold(down)
    if not core.input then return end
    if down then
        if core.input.hold_key then pcall(core.input.hold_key, 0x10) end
        if core.input.call_wndproc then pcall(core.input.call_wndproc, 0x0100, 0x10, 0x002A0001) end   -- WM_KEYDOWN VK_SHIFT
    else
        if core.input.release_key then pcall(core.input.release_key, 0x10) end
        if core.input.call_wndproc then pcall(core.input.call_wndproc, 0x0101, 0x10, 0xC02A0001) end   -- WM_KEYUP VK_SHIFT
    end
end
local function key_vk(ch)
    if ch == "BS" then return 0x08 end
    if ch == "SHIFT" then return 0x10 end
    return string.byte(string.upper(ch))     -- 'A'..'Z' = 0x41..0x5A, '0'..'9' = 0x30..0x39
end
local function key_send(ty, box, e)
    if TYPE_KEY_WAY ~= "control" then key_msg(e.ch, e.down); return end
    if e.ch == "SHIFT" then shift_hold(e.down); return end
    if not e.down then return end           -- press_key is a whole tap: key-ups need nothing
    local ok, done, err = pcall(function() return box:press_key(key_vk(e.ch)) end)
    if not (ok and done) then
        ty.key_err = (ty.key_err or 0) + 1
        log_once("type_key", "name box refused a key: " .. tostring(ok and err or done), 10000)
    end
end
local function typing_release(ty)
    if not ty or not ty.held then return end
    if TYPE_KEY_WAY == "control" then
        if ty.held.SHIFT then shift_hold(false) end
    else
        for ch in pairs(ty.held) do key_msg(ch, false) end
    end
    ty.held = {}
end
-- start typing `text` into the edit control `box`; returns the typing state or nil (then paste)
local function typing_start(cmd, box, text, t)
    if TYPE_NAME ~= "keys" or not typable(text) or not box then return nil end
    if TYPE_KEY_WAY == "control" then
        local okm, m = pcall(function() return box.press_key end)
        if not (okm and m) then return nil end
    elseif not (core.input and core.input.call_wndproc) then return nil end
    local p = pick_typist(cmd)
    local ev, keys = plan_timeline(text, p)
    pcall(function() return box:set_text("") end)
    pcall(function() return box:click() end)
    pcall(function() return box:set_focus() end)
    local typos = 0
    for _, k in ipairs(keys) do if k.typo then typos = typos + 1 end end
    log(string.format("create: typing %s as typist %s (%d keys, %d typo%s, ~%d ms, IKI %.0f ms, hold %.0f ms)",
        text, p.id and ("#" .. tostring(p.id)) or "default", #keys, typos, typos == 1 and "" or "s", math.floor(ev[#ev].at), p.base_iki, p.hold))
    return { text = text, ev = ev, i = 1, t0 = t, held = {} }
end
-- send what is due; returns true when every event has been sent
local function typing_step(ty, t, box)
    local el = t - ty.t0
    while ty.ev[ty.i] and ty.ev[ty.i].at <= el do
        local e = ty.ev[ty.i]
        key_send(ty, box, e)
        ty.held[e.ch] = e.down or nil
        ty.i = ty.i + 1
    end
    return ty.ev[ty.i] == nil
end

---------------------------------------------------------------- character creation by clicks (Classic World login screens)
-- The login screens are one big scene of 800x600 pages; only the page on screen sits near y = 36. Control ids (read with the
-- ui_dump script): character select 2001 select / 2002 create / 2003 delete; creation page 5000 name box, 2000 CHECK, 2001 OK,
-- 4000+2i / 4001+2i = stat i down / up (0 STR, 1 DEX, 2 INT, 3 LUK); the "available, create?" box has 1000 OK / 1001 Cancel, the
-- "already in use" / "cannot use" box has no controls (Enter closes it).
local CLICK_GAP_MS = 180
local NAME_C = { "b", "d", "f", "g", "h", "j", "k", "l", "m", "n", "p", "r", "s", "t", "v", "z", "ch", "sh", "br", "tr" }
local NAME_V = { "a", "e", "i", "o", "u", "ai", "ea", "ou", "ia" }

local function gen_name(extra_digits)
    local n = ""
    for _ = 1, math.random(2, 3) do n = n .. NAME_C[math.random(#NAME_C)] .. NAME_V[math.random(#NAME_V)] end
    if math.random() < 0.5 then n = n .. NAME_C[math.random(#NAME_C)] end
    if extra_digits or #n < 5 then n = n .. tostring(math.random(10, 99)) end
    n = string.upper(string.sub(n, 1, 1)) .. string.sub(n, 2)
    return string.sub(n, 1, 10)
end

local function ctl_map(w)
    local have = {}
    local ok, cs = pcall(function() return w:get_controls() end)
    if ok and type(cs) == "table" then
        for _, c in ipairs(cs) do
            local okid, id = pcall(function() return c:get_id() end)
            if okid and id then have[id] = c end
        end
    end
    return have
end

local function find_page(ids)            -- the page on screen (y near 36) that holds all these control ids
    if not (core.game_ui and core.game_ui.get_windows) then return nil end
    local okw, ws = pcall(core.game_ui.get_windows)
    if not okw or type(ws) ~= "table" then return nil end
    for _, w in ipairs(ws) do
        local okp, p = pcall(function() return w:get_position() end)
        if okp and type(p) == "table" and p.y >= 0 and p.y <= 120 and p.x >= 0 and p.x <= 300 then
            local have = ctl_map(w)
            local all = true
            for _, id in ipairs(ids) do if not have[id] then all = false; break end end
            if all then return w, have end
        end
    end
    return nil
end

local function find_box()                -- the small question / notice box of the creation screen
    if not (core.game_ui and core.game_ui.get_windows) then return nil end
    local okw, ws = pcall(core.game_ui.get_windows)
    if not okw or type(ws) ~= "table" then return nil end
    for _, w in ipairs(ws) do
        local okk, k = pcall(function() return w:get_kind() end)
        local oks, sz = pcall(function() return w:get_size() end)
        if okk and (k == "dialog" or k == "message_box") and oks and type(sz) == "table"
            and sz.width >= 180 and sz.width <= 340 and sz.height >= 90 and sz.height <= 220 then
            return w, ctl_map(w)
        end
    end
    return nil
end

local function enabled(c)
    local ok, v = pcall(function() return c:is_enabled() end)
    return ok and v == true
end

local function click(c)
    local ok, done, err = pcall(function() return c:click() end)
    if not (ok and done) then log_once("cc_click", "click refused: " .. tostring(ok and err or done), 10000) end
    return ok and done
end

-- A question box of the login screens takes no click from core.game_ui ("a dialog box is waiting for an answer", even for its own
-- OK) and no mouse message either; Enter answers it (OK). Three ways to press Enter, tried in turn until the box goes away (each try
-- is logged, so the console shows which one this game takes): the box's own key press, the Enter key as window messages
-- (WM_KEYDOWN + WM_CHAR, WM_KEYUP on the next tick), core.input.press_key.
local function key_step()                     -- true while an Enter is being sent (its key-up goes out one tick later)
    if not (st.cc and st.cc.keyup) then return false end
    if type(st.cc.keyup) == "number" and now_ms() < st.cc.keyup then return true end   -- the key is still held (typist's hold time)
    pcall(core.input.call_wndproc, 0x0101, 0x0D, 0xC01C0001)   -- WM_KEYUP VK_RETURN
    st.cc.keyup = nil
    return true
end

local function send_enter(box, k)
    local way = (k - 1) % 3 + 1                 -- 1 = window message (what this game took, 03:21 test), then the other two
    if way == 3 then
        local ok, r, e = pcall(function() return box:press_key(0x0D) end)
        log("create: Enter, box key -> " .. tostring(ok and r) .. ((ok and e) and (" " .. tostring(e)) or (not ok and (" " .. tostring(r)) or "")))
    elseif way == 1 and core.input and core.input.call_wndproc then
        pcall(core.input.call_wndproc, 0x0100, 0x0D, 0x001C0001)   -- WM_KEYDOWN VK_RETURN
        pcall(core.input.call_wndproc, 0x0102, 0x0D, 0x001C0001)   -- WM_CHAR '\r'
        local p = pick_typist(st.cmd)
        st.cc.keyup = now_ms() + math.max(30, lognorm(p.hold * 0.85, p.hold_cv))   -- key-up after a typist's hold time
        log("create: Enter, window message")
    else
        local ok, e = pcall(core.input.press_key, 0x0D)
        log("create: Enter, key press -> " .. tostring(ok) .. (ok and "" or (" " .. tostring(e))))
    end
end

local function press_box_ok(box, bh)           -- the box's OK: Enter (its control does not take a click while the box waits)
    st.cc.enters = (st.cc.enters or 0) + 1
    send_enter(box, st.cc.enters)
    return "enter"
end

local function any_box()
    if not (core.game_ui and core.game_ui.get_windows) then return nil end
    local okw, ws = pcall(core.game_ui.get_windows)
    if not okw or type(ws) ~= "table" then return nil end
    for _, w in ipairs(ws) do
        local okk, k = pcall(function() return w:get_kind() end)
        local oks, sz = pcall(function() return w:get_size() end)
        if okk and (k == "dialog" or k == "message_box") and oks and type(sz) == "table"
            and sz.width >= 150 and sz.width <= 520 and sz.height >= 80 and sz.height <= 420 then
            return w, sz
        end
    end
    return nil
end

local function slot_xy(index)               -- SLOT_POS for a character's place on screen (0-based), or nil
    local i = 0
    for part in string.gmatch(SLOT_POS or "", "[^;]+") do
        if i == index then
            local x, y = string.match(part, "^%s*(%-?%d+)%s*,%s*(%-?%d+)%s*$")
            if x then return tonumber(x), tonumber(y) end
            return nil
        end
        i = i + 1
    end
    return nil
end

local function window_at(x, y)              -- the smallest window (child windows too) that covers a point of the game screen
    local best, area
    local function walk(w, depth)
        local okp, p = pcall(function() return w:get_position() end)
        local oks, sz = pcall(function() return w:get_size() end)
        if okp and oks and p and sz and x >= p.x and y >= p.y and x < p.x + sz.width and y < p.y + sz.height then
            local a = sz.width * sz.height
            if not area or a < area then best, area = w, a end
        end
        if depth < 5 then
            local okk, kids = pcall(function() return w:get_child_windows() end)
            if okk and type(kids) == "table" then for _, c in ipairs(kids) do walk(c, depth + 1) end end
        end
    end
    for _, w in ipairs(core.game_ui.get_windows() or {}) do walk(w, 0) end
    return best
end

local function cc_reset(why)
    if why then log("create: " .. why) end
    if st.cc then typing_release(st.cc.ty) end     -- no key is left held down
    st.cc = nil
end

local function submit_name(cc, have, want, t)   -- the name is in the box: read it back and press the big OK
    local okg, got = pcall(function() return have[5000]:get_text() end)
    cc.name = (okg and type(got) == "string" and got ~= "") and got or want
    -- the big OK asks "available - create?" itself (that is how a character was made by hand); CHECK is the fallback
    click(have[2001])
    cc.phase, cc.t, cc.asked, cc.oks, cc.enters, cc.coded, cc.again = "verdict", t, false, 0, 0, nil, nil
    cc.ty, cc.ok_at = nil, nil
    log("create: name " .. tostring(cc.name) .. " -> OK")
end

local function click_create(cmd, step, n)
    local t = now_ms()
    local cc = st.cc
    if cc and cc.phase == "done" then                       -- made: tell the server until it answers (needCreate turns false)
        if due("created_report", 3000) then report({ event = "char_created", charName = cc.name, class = cmd.class }) end
        return
    end
    if cc and key_step() then return end
    if cc and t - cc.t < CLICK_GAP_MS then return end
    if not cc then
        if type(n) ~= "number" then return end              -- starts at character select only
        if not park_login_slot() then return end
        local acs = core.autochar and core.autochar.get_status and core.autochar.get_status()
        if acs and (acs.request == "pending" or acs.request == "finishing") then   -- Violet's own creation would keep making characters
            pcall(core.autochar.cancel)
            log_once("ac_cancel", "Violet Auto Char creation was running: cancelled (this script makes the character)", 60000)
            return
        end
        if acs and acs.enabled then pcall(core.autochar.disable); return end
        local empty = core.login.get_empty_slot_count()
        if empty ~= nil and empty <= 0 then
            report_error("no_slot", "no empty character slot")
            return
        end
        if not STAT_PLAN[cmd.class or ""] then
            report_error("create_failed", "no stat plan for job " .. tostring(cmd.class))
            return
        end
        st.cc = { phase = "select", t = t, start = t, before = n, tries = 0, rounds = 0, clicks = 0 }
        if TYPE_NAME == "keys" then typist_request() end   -- asked now, ready long before the name page
        st.create_state = "started"
        log("creating character by clicks (job " .. tostring(cmd.class) .. ")")
        return
    end
    if t - cc.start > 180000 then                            -- three minutes for one character: start over from character select
        cc_reset("gave up after 3 minutes, starting again")
        report_error("create_failed", "character creation by clicks took too long (phase " .. tostring(cc.phase) .. ")")
        return
    end
    local plan = STAT_PLAN[cmd.class or ""] or { 0, 1 }

    if cc.phase == "select" then
        if type(n) ~= "number" then return end                -- character select only (another login page also has 2001-2003)
        local _, have = find_page({ 2001, 2002, 2003 })
        if not have then return end
        if click(have[2002]) then cc.phase, cc.t = "form", t end
        return
    end

    local page, have = find_page({ 5000, 2000, 4000, 4001, 4006, 4007 })
    if cc.phase == "form" then
        if not page then
            if t - cc.t > 15000 then                                 -- the click did not take: press Create again (at character select)
                local box, bsz = any_box()
                log("create: no creation screen 15 s after Create (step " .. tostring(step) .. ", characters " .. tostring(n) ..
                    (box and (", a " .. tostring(bsz.width) .. "x" .. tostring(bsz.height) .. " box open") or ", no box") .. ")")
                cc.phase, cc.t = "select", t
            end
            return
        end
        cc.phase, cc.t = "down", t
        return
    end
    if cc.phase == "wait_done" and st.pk.created_t and st.pk.created_t >= cc.t - 2000 and not cc.made_seen then
        cc.made_seen = true                                  -- the server made it (in 0x0014); what was sent (out 0x008A) is logged
        local cs = st.pk.create_sent
        if cs and cs.st then
            log(string.format("create: the server made %s, STR %d DEX %d INT %d LUK %d", tostring(cs.name), cs.st[1], cs.st[2], cs.st[3], cs.st[4]))
        end
    end
    if not page then
        if cc.ty then typing_release(cc.ty) end      -- the page went away while typing: let go of every key
        if cc.phase == "wait_done" and type(n) == "number" then       -- back at character select
            if n > cc.before or cc.made_seen then
                cc.phase = "done"
                st.created_name, st.create_state = cc.name, "reported"
                log("character made: " .. tostring(cc.name))
                report({ event = "char_created", charName = cc.name, class = cmd.class })
            elseif t - cc.t > 20000 then
                cc_reset("no new character after the OK, starting again")
            end
        elseif type(n) == "number" and t - cc.t > 15000 then
            cc_reset("left the creation screen, starting again")
        end
        return
    end

    if cc.phase == "down" then                               -- every stat to 4: all points go to the pool
        for i = 0, 3 do
            local c = have[4000 + 2 * i]
            if c and enabled(c) then
                cc.clicks = cc.clicks + 1
                if cc.clicks > 80 then cc_reset("stat buttons do not react"); return end
                click(c); cc.t = t
                return
            end
        end
        cc.phase, cc.t, cc.up = "up", t, { 4001 + 2 * plan[1], 4001 + 2 * plan[1], 4001 + 2 * plan[1], 4001 + 2 * plan[1],
            4001 + 2 * plan[1], 4001 + 2 * plan[1], 4001 + 2 * plan[1], 4001 + 2 * plan[1], 4001 + 2 * plan[2] }
        return
    end
    if cc.phase == "up" then                                 -- main 4 -> 12, second 4 -> 5
        local id = table.remove(cc.up, 1)
        if id then
            if have[id] and enabled(have[id]) then click(have[id]) end
            cc.t = t
            return
        end
        cc.phase, cc.t = "check_stats", t
        return
    end
    if cc.phase == "check_stats" then                        -- pool empty (every "up" off), the two others at 4 (their "down" off)
        if t - cc.t < 400 then return end
        local ok = true
        for i = 0, 3 do
            if enabled(have[4001 + 2 * i]) then ok = false end
            local low = (i ~= plan[1] and i ~= plan[2])
            if low == enabled(have[4000 + 2 * i]) then ok = false end
        end
        if ok then
            cc.phase, cc.t = "name", t
        else
            cc.rounds = cc.rounds + 1
            if cc.rounds > 3 then cc_reset("stats did not come out right"); report_error("create_failed", "stat buttons did not give the planned stats"); return end
            cc.phase, cc.t, cc.clicks = "down", t, 0
        end
        return
    end
    if cc.phase == "name" then
        local last = st.pk.check_sent
        if last and t - last.t < NAME_GAP_MS then return end   -- a name check quicker than this is answered 0x7C
        if TYPE_NAME == "keys" and not typist_ready(t) then return end   -- the typist answer, up to TYPIST_WAIT_MS
        -- the name: the server's list first (cmd.newName); one the game refused waits up to 8 s for the next one, then a made-up name
        cc.refused = cc.refused or {}
        local srv = type(cmd.newName) == "string" and cmd.newName ~= "" and cmd.newName or nil
        if srv and cc.refused[string.lower(srv)] and t - (cc.refused_t or 0) < 8000 then return end
        cc.tries = cc.tries + 1
        if cc.tries > 12 then cc_reset("no name was accepted"); report_error("create_failed", "12 names refused in a row"); return end
        cc.from_server = srv ~= nil and not cc.refused[string.lower(srv)]
        local want = cc.from_server and srv or gen_name(cc.tries > 2)
        cc.want = want
        cc.type_tries = 1
        cc.ty = typing_start(cmd, have[5000], want, t)   -- typed key by key (phase "typing"); nil = pasted below
        if cc.ty then cc.phase, cc.t = "typing", t; return end
        log("create: name " .. tostring(want) .. " cannot be typed key by key -> pasted")
        local okt, done = pcall(function() return have[5000]:set_text(want) end)
        if not (okt and done) then log_once("cc_name", "the name box refused the text", 10000) end
        submit_name(cc, have, want, t)
        return
    end
    if cc.phase == "typing" then
        if not typing_step(cc.ty, t, have[5000]) then return end
        if not cc.ok_at then cc.ok_at = t + 150 + lognorm(450, 0.5); return end   -- a short look at the name before OK (keys land meanwhile)
        if t < cc.ok_at then return end
        local want = cc.want
        local okg, got = pcall(function() return have[5000]:get_text() end)
        if not (okg and got == want) then
            typing_release(cc.ty)
            cc.type_tries = (cc.type_tries or 1) + 1
            if cc.type_tries <= TYPE_MAX_TRIES then        -- clear the box and type the same name again
                log("create: typed text came out as " .. tostring(okg and got) .. ", wanted " .. tostring(want) .. " -> typing again (" .. tostring(cc.type_tries) .. "/" .. tostring(TYPE_MAX_TRIES) .. ")")
                cc.ok_at = nil
                cc.ty = typing_start(cmd, have[5000], want, t)
                if cc.ty then cc.t = t; return end
            end
            log("create: typing " .. tostring(want) .. " did not come out right " .. tostring(TYPE_MAX_TRIES) .. " times -> this name is pasted")
            pcall(function() return have[5000]:set_text(want) end)
        end
        submit_name(cc, have, want, t)
        return
    end
    if cc.phase == "verdict" or cc.phase == "closing" then
        local nc = st.pk.name_check                          -- the server's answer to the name (in 0x0013), when it came after the OK
        if cc.phase == "verdict" and nc and nc.t >= cc.t and same_name(nc.name, cc.name) and not cc.coded then
            cc.coded = true
            if nc.code == 0 then
                log("create: name " .. tostring(cc.name) .. " available (0x00)")
            elseif nc.code == 0x7C then                      -- too quick: the same name again after the gap, not a new one
                log("create: name " .. tostring(cc.name) .. " checked too quickly (0x7C): again in a moment")
                cc.again = true
            else
                log(string.format("create: name %s refused (0x%02X)", tostring(cc.name), nc.code))
                cc.refused = cc.refused or {}
                if cc.from_server and not cc.refused[string.lower(tostring(cc.name))] then   -- off the server's list for good
                    st.outbox[#st.outbox + 1] = { event = "name_taken", name = cc.name, code = string.format("0x%02X", nc.code) }
                end
                cc.refused[string.lower(tostring(cc.name))], cc.refused_t = true, t
            end
        end
        local box, bh = find_box()
        if box then
            cc.box_at = cc.box_at or t
            if t - cc.box_at < 800 then return end           -- a box gets its buttons a moment after it opens: decide after that
            if bh[1000] then                                 -- "available - create this character?" -> OK (in either phase)
                local how = press_box_ok(box, bh)
                cc.phase, cc.t, cc.box_at = "wait_done", t, nil
                log("create: name available -> OK (" .. tostring(how) .. ")")
                return
            end
            -- no buttons: "already in use" / "cannot use". Enter, then its OK by position, then try another name
            if cc.phase == "verdict" then
                cc.enters = 1
                send_enter(box, 1)
                cc.phase, cc.t = "closing", t
                log("create: name " .. tostring(cc.name) .. " refused")
                cc.refused = cc.refused or {}
                if not cc.again and cc.from_server and not cc.refused[string.lower(tostring(cc.name))] then   -- no packet answer seen: the box says it
                    st.outbox[#st.outbox + 1] = { event = "name_taken", name = cc.name, code = "box" }
                end
                if not cc.again then cc.refused[string.lower(tostring(cc.name))], cc.refused_t = true, t end
            elseif t - cc.t > 1200 then                      -- still open: Enter the next way
                cc.enters = (cc.enters or 0) + 1
                send_enter(box, cc.enters)
                cc.t = t
            end
            return
        end
        cc.box_at = nil
        if cc.phase == "closing" then
            if cc.again then                                 -- 0x7C: the same name once the gap has passed
                local last = st.pk.check_sent
                if last and t - last.t < NAME_GAP_MS then return end
                cc.again, cc.coded = nil, nil
                click(have[2001])
                cc.phase, cc.t = "verdict", t
                log("create: name " .. tostring(cc.name) .. " -> OK again")
                return
            end
            cc.phase, cc.t, cc.coded = "name", t, nil
            return
        end
        if t - cc.t > 6000 and not cc.asked then             -- OK gave no answer: CHECK asks too
            click(have[2000]); cc.asked, cc.t = true, t
        elseif t - cc.t > 6000 then
            cc.phase, cc.t = "name", t
        end
        return
    end
    if cc.phase == "wait_done" then
        local box, bh = find_box()
        if box and bh[1000] then
            if t - cc.t > 1500 then press_box_ok(box, bh); cc.t = t; cc.oks = cc.oks + 1 end
        elseif t - cc.t > 4000 then                          -- the box closed but no character: the big OK once more
            cc.oks = cc.oks + 1
            if cc.oks > 4 then cc.phase, cc.t = "name", t; return end
            click(have[2001]); cc.phase, cc.t = "verdict", t
            log("create: still on the creation screen -> OK again")
        end
        return
    end
end


---------------------------------------------------------------- logging in by clicks (Classic World character select)
-- switch_character does not get through Classic's character select: "Select a character" (2001) opens a pick box (check boxes +
-- OK 2001 / Cancel 2000) that is answered with Enter like every box after it. The character goes to the front first, so the
-- box's default (the first one) is it.
local function click_login(cmd, n)
    local t = now_ms()
    local lg = st.lg
    if lg and lg.keyup then pcall(core.input.call_wndproc, 0x0101, 0x0D, 0xC01C0001); lg.keyup = nil; return end
    if lg and t - lg.t < CLICK_GAP_MS then return end
    if not lg then
        st.lg = { phase = "front", t = t, start = t, tries = 0, enters = 0 }
        log("login: " .. tostring(cmd.charName) .. " by Select a character")
        return
    end
    if t - lg.start > 120000 then
        st.lg = nil
        report_error("login_failed", "could not log in " .. tostring(cmd.charName) .. " by Select a character")
        return
    end
    if lg.phase == "front" then
        if type(n) ~= "number" then return end
        local target
        for _, c in ipairs(core.login.get_characters() or {}) do
            if type(c) == "table" and same_name(c.name, cmd.charName) then target = c end
        end
        -- "Select a character" logs in the character the GAME has selected (after a logout: the one that just played), not the first
        -- one (21 run #3 kept landing on the third character). Ways to get the right one selected, the next one after each wrong
        -- login (st.wrong): the page's own character list (list:select moves the selection like the arrow keys), "to the front" when
        -- it is not first already (it worked for the new characters), Violet's switch_character (its boxes get Enter below). All used
        -- up: no more tries (login_failed), so it never loops. The order is fixed per character until it is logged in.
        local page = find_page({ 2001, 2002, 2003 })
        local okl, list = pcall(function() return page and page:get_list() end)
        list = okl and list or nil
        local key = string.lower(tostring(cmd.charName))
        if not st.ways[key] then
            local w, moves = {}, target and target.index ~= 0
            if target and slot_xy(target.index) then
                w = { "slot", "slot" }                       -- picked by clicking it; two tries, then stop (no Violet login call)
            else
                if list then w[#w + 1] = "list" end
                if moves then w[#w + 1] = "front" end
                w[#w + 1] = "switch"
                if not moves then w[#w + 1] = "front" end
            end
            st.ways[key] = w
        end
        local wrong = st.wrong[key] or 0
        lg.way = lg.way or st.ways[key][wrong + 1]
        if not lg.said then
            lg.said = true
            local okc, cnt = pcall(function() return list and list:get_count() end)
            local oks, sel = pcall(function() return list and list:get_selected() end)
            log("login: " .. tostring(cmd.charName) .. " at place " .. tostring(target and target.index) .. " of " .. tostring(n) ..
                "; the page's list " .. (list and ("count " .. tostring(okc and cnt) .. ", selected " .. tostring(oks and sel)) or "none") ..
                "; wrong logins so far " .. tostring(wrong) .. " -> way " .. tostring(lg.way))
        end
        if not lg.way then
            if due("login_stuck", 60000) then
                report_error("login_failed", "logged in as another character " .. tostring(wrong) .. " times instead of " .. tostring(cmd.charName) .. ": stopped")
            end
            return
        end
        if not target then lg.phase, lg.t = "select", t; return end
        if lg.way == "slot" then
            if not lg.slotted then
                local x, y = slot_xy(target.index)
                local w = x and window_at(x, y)
                local okw, wp = pcall(function() return w and w:get_position() end)
                if not (w and okw and wp) then log_once("slot_win", "login: nothing on screen at the slot of " .. tostring(cmd.charName), 10000); return end
                local okc, r, e = pcall(function() return w:click_at(x - wp.x, y - wp.y) end)
                lg.slotted = t
                log("login: " .. tostring(cmd.charName) .. " clicked at place " .. tostring(target.index + 1) .. " (" .. tostring(x) .. "," .. tostring(y) ..
                    "): " .. tostring(okc and r) .. ((okc and e) and (" " .. tostring(e)) or ""))
                return
            end
            if t - lg.slotted < 500 then return end
            lg.phase, lg.t = "select", t
            return
        end
        if lg.way == "list" then
            local oks, sel = pcall(function() return list and list:get_selected() end)
            if oks and sel == target.index then
                log("login: " .. tostring(cmd.charName) .. " is selected (list " .. tostring(sel) .. ")")
                lg.phase, lg.t = "select", t
                return
            end
            if not lg.listed then
                lg.listed = t
                local ok, r, e = pcall(function() return list:select(target.index) end)
                log("login: list select " .. tostring(sel) .. " -> " .. tostring(target.index) .. ": " .. tostring(ok and r) .. ((ok and e) and (" " .. tostring(e)) or (not ok and (" " .. tostring(r)) or "")))
            elseif t - lg.listed > 3000 then                  -- it did not move: the next way, right away
                log("login: the list selection did not move (" .. tostring(sel) .. "): the next way")
                st.wrong[key] = wrong + 1
                st.lg = nil
            end
            return
        end
        if lg.way == "switch" then
            if not lg.switched then
                lg.switched = true
                local ok, r, e = pcall(core.login.switch_character, target.name)
                log("login: switch_character " .. tostring(target.name) .. ": " .. tostring(ok and r) .. ((ok and e) and (" " .. tostring(e)) or ""))
                lg.phase, lg.t = "answer", t                      -- Violet logs in; the boxes on the way get Enter
                return
            end
            lg.phase, lg.t = "select", t
            return
        end
        if target.index ~= 0 and (lg.moves or 0) < 3 then
            if t - (lg.moved or -1e9) > 3000 then
                pcall(core.login.move_character_to_front, target)
                lg.moved, lg.moves = t, (lg.moves or 0) + 1
                log("login: " .. tostring(cmd.charName) .. " to the front")
            end
            return
        end
        lg.phase, lg.t = "select", t
        return
    end
    if lg.phase == "select" then
        if type(n) ~= "number" then return end                -- character select only
        local _, have = find_page({ 2001, 2002, 2003 })
        if have and enabled(have[2001]) and click(have[2001]) then
            lg.phase, lg.t = "answer", t
            log("login: Select a character")
        elseif t - lg.t > 15000 then
            lg.phase, lg.t = "front", t
        end
        return
    end
    if lg.phase == "answer" then                         -- every box on the way in (pick, confirm, notice) gets Enter
        local box, sz = any_box()
        if box then
            if t - lg.t >= 1000 then
                local pick = sz.width >= 300 and sz.width <= 360 and sz.height >= 210 and sz.height <= 260   -- the box after Select (333x238)
                if not pick and lg.picked and type(n) == "number" and not lg.refused_now then
                    -- a notice after the pick box while still at character select: the game did not let it in ("Having trouble
                    -- logging in?"). Seen for whole proxies (64.93.40.172 / .173 / .175, 2026-12-08): the server counts it per proxy
                    lg.refused_now = true
                    lg.refused = (lg.refused or 0) + 1
                    log("login: refused at character select (a " .. tostring(sz.width) .. "x" .. tostring(sz.height) ..
                        " notice after Select): the game did not let " .. tostring(cmd.charName) .. " in (" .. tostring(lg.refused) .. ")")
                    st.outbox[#st.outbox + 1] = { event = "error", code = "login_refused", msg = "the game did not let " .. tostring(cmd.charName) ..
                                                  " in at character select (" .. tostring(sz.width) .. "x" .. tostring(sz.height) .. " notice)" }   -- sent for sure
                end
                if lg.enters >= 8 then st.lg = nil; report_error("login_failed", "boxes kept coming after Select a character"); return end
                lg.picked = lg.picked or pick
                lg.enters = lg.enters + 1
                pcall(core.input.call_wndproc, 0x0100, 0x0D, 0x001C0001)
                pcall(core.input.call_wndproc, 0x0102, 0x0D, 0x001C0001)
                lg.keyup, lg.t = true, t
                log("login: Enter on a " .. tostring(sz.width) .. "x" .. tostring(sz.height) .. " box")
            end
            return
        end
        if lg.refused_now and type(n) == "number" then     -- refused: not hammering the server; twice -> a 10 min pause
            if (lg.refused or 0) >= 2 then
                st.lg = nil
                st.refused_until = t + 600000
                log("login: refused twice: no new try for 10 min (the dashboard looks at the proxy)")
                return
            end
            if t - lg.t < 60000 then return end
            lg.refused_now, lg.picked = nil, nil
            lg.tries = lg.tries + 1
            lg.phase, lg.t = "front", t
            return
        end
        if t - lg.t > 15000 and type(n) == "number" then  -- back at character select with nothing in the way: Select again
            lg.tries = lg.tries + 1
            lg.phase, lg.t = "front", t
        end
        return
    end
end

local function play_login(cmd)
    local step = core.login.get_step()
    if CREATE_MODE == "click" and not st.cc and not st.lg then   -- the login screens belong to the home profile (Auto Login on, no farming)
        local home = home_profile()
        if home and not on_profile(home) then
            if due("home_sw", 15000) then
                log("login screen: settings profile " .. home .. " (Auto Login on, slot parked, no farming script) " .. tostring(core.profiles.switch(home)))
            end
            return
        end
    end
    if step == 1 and type(core.get_setting) == "function" then
        local ok, on = pcall(core.get_setting, "autos.auto_login.enabled")
        if ok and on == false then log_once("al_off", "Auto Login is off: turn it on in this settings profile (it picks the world and channel)", 120000) end
    end
    -- Character select: GMS calls it step 2, Classic World step 3 (1 world, 2 channel, 3 character select, 4 creation). The
    -- character count answers only on that screen, so it is what tells it; step 2 stays as the fallback.
    local n = core.login.get_char_count and core.login.get_char_count()
    if type(n) == "number" then st.char_count = n end
    if CREATE_MODE == "click" and cmd.action == "level" and (cmd.needCreate or (st.cc and st.cc.phase == "done")) then
        if cmd.needCreate then click_create(cmd, step, n); return end
    end
    if st.lg and LOGIN_BY_CLICKS and not cmd.needCreate and cmd.charName and cmd.charName ~= "" then
        click_login(cmd, n)                                  -- a login by clicks under way (the screens change while it goes in)
        return
    end
    if st.refused_until and now_ms() < st.refused_until and LOGIN_BY_CLICKS and not cmd.needCreate then
        log_once("refused_wait", "login refused twice: waiting 10 min before the next try", 600000)
        return
    end
    if type(n) ~= "number" and step ~= 2 then return end   -- world/channel select and the creation screens belong to Auto Login / Auto Char
    if cmd.action == "level" and cmd.needCreate then
        create_flow(cmd)
        return
    end
    st.cc = nil
    if st.created_name or st.create_state then      -- server acknowledged the new character
        st.created_name, st.create_state = nil, nil
        core.autochar.cancel()
    end
    if not cmd.charName or cmd.charName == "" then
        report_error("no_char", "no character known for this account")
        return
    end
    -- the character must be in the list (a fresh one shows up a moment after it is made; a deleted one never): no login try until then
    local list = core.login.get_characters and core.login.get_characters()
    if type(list) == "table" then
        local found
        for _, c in ipairs(list) do
            if type(c) == "table" and same_name(c.name, cmd.charName) then found = c end
        end
        if not found or found.ghost then
            local t = now_ms()
            st.missing_since = st.missing_since or t
            if t - st.missing_since >= 20000 then
                if due("char_missing", 30000) then
                    log("character " .. tostring(cmd.charName) .. (found and " is being deleted" or " is not on this account") .. ": telling the server")
                    report({ event = "char_missing", charName = cmd.charName, count = #list })
                end
            else
                log_once("char_wait", "waiting for " .. tostring(cmd.charName) .. " in the character list", 10000)
            end
            return
        end
    end
    st.missing_since = nil
    if LOGIN_BY_CLICKS then click_login(cmd, n) else ensure_char(cmd.charName) end
end

-- Right after a login (above all the first one of a new character) a notice box can sit on the field and block the game: it gets
-- Enter (a window message, the way the login boxes took it) before anything else happens, the job profile included.
local function field_popup()
    local t = now_ms()
    st.field_since = st.field_since or t
    if t - st.field_since > 12000 then return false end
    if st.field_keyup then pcall(core.input.call_wndproc, 0x0101, 0x0D, 0xC01C0001); st.field_keyup = nil; return true end
    local box, sz = any_box()
    if box then
        if t - (st.field_enter_t or -1e9) >= 1200 and (st.field_enters or 0) < 4 then
            st.field_enters = (st.field_enters or 0) + 1
            pcall(core.input.call_wndproc, 0x0100, 0x0D, 0x001C0001)
            pcall(core.input.call_wndproc, 0x0102, 0x0D, 0x001C0001)
            st.field_keyup, st.field_enter_t = true, t
            log("field: Enter on a " .. tostring(sz.width) .. "x" .. tostring(sz.height) .. " box after the login")
        end
        return true
    end
    return t - st.field_since < 2500                         -- the box comes a moment after the field: wait for it first
end

local function play_field(cmd)
    local player = core.object_manager.get_local_player()
    if not player or not player:is_valid() then return end
    local name = player:get_name()
    if field_popup() then return end

    if cmd.action == "level" and cmd.needCreate and st.create_state and st.cc and st.created_name then
        if due("created_report", 3000) then report({ event = "char_created", charName = st.created_name, class = cmd.class }) end
        return                                               -- made by clicks and straight into the field: report it, no logout
    end
    if cmd.action == "level" and cmd.needCreate and st.create_state and CREATE_MODE ~= "click" then
        -- this script just made a character and the game took it straight into the field: report it, never log it out
        local acs = core.autochar.get_status()
        local r = acs and acs.request
        if r == "pending" or r == "finishing" then return end
        if r == "created" then
            st.created_name = st.created_name or acs.last_submitted_name or name
            st.create_state = "reported"
            if due("created_report", 3000) then report({ event = "char_created", charName = st.created_name, class = cmd.class }) end
            return
        end
    end
    if cmd.action == "level" and cmd.needCreate then
        -- next character: its CREATION profile goes on HERE (in the field Auto Login does nothing while the script restarts), Auto Login
        -- is parked on an empty slot so it cannot log the old character back in, then log out to character select and create
        if CREATE_MODE == "click" then safe_logout("next character"); return end   -- clicks set the stats themselves: no creation profile
        if not job_profile_ready(cmd.createProfile or cmd.profile) then return end
        if not park_login_slot() then return end
        if due("logout", RETRY_MS) then core.logout() end
        return
    end
    st.lg = nil
    if cmd.charName and cmd.charName ~= "" and not same_name(name, cmd.charName) then
        if LOGIN_BY_CLICKS and not st.wrong_seen then        -- this script's login landed on another character: the next try another way
            st.wrong_seen = true
            local k = string.lower(tostring(cmd.charName))
            st.wrong[k] = (st.wrong[k] or 0) + 1
            log("login landed on " .. tostring(name) .. " instead of " .. tostring(cmd.charName) .. " (" .. tostring(st.wrong[k]) .. ")")
        end
        if LOGIN_BY_CLICKS then                              -- another character: to character select, it is logged in from there
            safe_logout("in the game as " .. tostring(name) .. ", wanted " .. tostring(cmd.charName))
        elseif due("switch_char", RETRY_MS) then core.login.switch_character(cmd.charName) end
        return
    end
    if cmd.charName then st.wrong[string.lower(tostring(cmd.charName))], st.ways[string.lower(tostring(cmd.charName))] = nil, nil end
    if st.created_name or st.create_state then
        st.created_name, st.create_state = nil, nil
        core.autochar.cancel()
    end

    local want = cmd.profile
    if want then
        if not job_profile_ready(want) then return end      -- the LEVELING profile, once the character is in the game
        if st.profile_reported ~= want then
            st.profile_reported = want
            report({ event = "profile_set", profile = want })
        end
    end
end

---------------------------------------------------------------- 집결 (gather): go to one channel + map and stay
local function gather_fail(g, why)
    g.state, g.why, g.failed = "failed", why, true       -- stays failed until the dashboard starts a new gather
    log_once("gather_fail", "gather failed: " .. tostring(why), 60000)
end

local function gather_end()
    local g = st.g
    st.g = nil
    if g and g.rush_at then                              -- released on the way: stop only the rush this script started
        local rs = core.rusher.get_status()
        if rs and rs.rushing and rs.destination == g.map then core.rusher.stop() end
    end
end

local function play_gather(cmd)
    local ch, map_id = cmd.channel, cmd.map
    if type(ch) ~= "number" or type(map_id) ~= "number" then return end
    local g = st.g
    if not g or g.id ~= cmd.id or g.ch ~= ch or g.map ~= map_id then
        g = { id = cmd.id, ch = ch, map = map_id, state = "wait", ch_tries = 0, ch_next = 0, rush_tries = 0 }
        st.g = g
    end
    if g.failed then return end
    local player = core.object_manager.get_local_player()
    if not player or not player:is_valid() then return end
    local map = core.object_manager.get_current_map()
    if not map or not map:is_valid() then return end
    local cur = core.get_channel_id()
    if cur == nil then return end
    if cur == ch and map:get_id() == map_id then
        g.state, g.why = "arrived", nil
        return
    end
    if type(core.is_auto_selling) == "function" and core.is_auto_selling() then   -- Violet's own auto-sell trip has the character: no move is asked until it is over
        g.state, g.why = "wait", "selling"
        return
    end
    if core.is_evading() then                            -- evasion is busy with the character: no move is asked until it is over
        g.state, g.why = "wait", "evading"
        return
    end
    local t = now_ms()
    local rs = core.rusher.get_status() or {}
    if cur ~= ch then
        if rs.action == "changing_channel" then
            g.state, g.why = "channel", nil
            return
        end
        if t < g.ch_next or t - st.g_ch_last < GATHER_RETRY_MS then return end                 -- excessive channel changes are blocked by Violet: one request per GATHER_RETRY_MS at most
        if g.ch_tries >= GATHER_CH_TRIES then
            return gather_fail(g, g.ch_rejected and "channel_rejected" or "channel_not_changed")
        end
        g.ch_tries, st.g_ch_last = g.ch_tries + 1, t
        g.ch_next = t + GATHER_RETRY_MS + math.random(0, GATHER_JITTER_MS)
        local ok = core.change_channel(ch)               -- false = rejected (in combat, or too many changes): tried again later
        g.ch_rejected = (ok ~= true)
        g.state, g.why = "channel", g.ch_rejected and "rejected" or nil
        log("gather: change to channel " .. tostring(ch) .. (g.ch_rejected and " rejected" or " asked") .. " (try " .. tostring(g.ch_tries) .. ")")
        return
    end
    -- on the channel, on another map: one rush, then only watch it
    if rs.rushing and rs.destination == map_id then
        if rs.action == "no_route" or rs.action == "npc_required" then   -- GMS keeps the rusher active on these until stop()
            core.rusher.stop()
            return gather_fail(g, rs.action)
        end
        if rs.action ~= "interrupted" then
            g.state, g.why = "moving", nil
            return
        end
    end
    if g.rush_at then
        if t - g.rush_at < 3000 then return end          -- the status follows a rush() call a moment later
        if not rs.rushing and rs.last_destination == map_id and rs.stop_reason == "no_route" then   -- Classic ends the rush itself
            return gather_fail(g, "no_route")
        end
        if t - g.rush_at < g.rush_gap then return end
        if g.rush_tries >= GATHER_RUSH_TRIES then
            return gather_fail(g, "rush_" .. tostring((not rs.rushing and rs.stop_reason) or rs.action or "stopped"))
        end
    end
    if t - st.g_rush_last < GATHER_RETRY_MS then return end
    g.rush_tries, st.g_rush_last = g.rush_tries + 1, t
    g.rush_at, g.rush_gap = t, GATHER_RETRY_MS + math.random(0, GATHER_JITTER_MS)
    core.rusher.rush(map_id)
    g.state, g.why = "moving", nil
    log("gather: rush to map " .. tostring(map_id) .. " (try " .. tostring(g.rush_tries) .. ")")
end

---------------------------------------------------------------- 드롭 이전 (dropxfer): drop the named items on the tower's spot
local XF_DROP_MS  = 900                                  -- one drop request per this long
local XF_REACH_MS = 40000                                -- walking to the tower's spot may take this long
local XF_NEAR_X, XF_NEAR_Y = 10, 60                      -- "on the tower's spot": this close in x, on the same level in y
local XF_CLEAR_MS = 2000                                 -- the map must show only our own characters for this long before a drop

local function xf_end(x, state, why)
    x.state, x.why, x.done = state, why, true
    log("dropxfer " .. state .. (why and (": " .. why) or "") .. " (" .. tostring(x.n) .. " items, " .. tostring(x.drops) .. " drops)")
end

-- name of a character on the map that is not one of ours; "?" when the list cannot be read (then nothing is dropped either)
local function xf_stranger(map, allow)
    if type(map.get_players) ~= "function" then return "?" end
    local ok, list = pcall(map.get_players, map)
    if not ok or type(list) ~= "table" then return "?" end
    for _, p in ipairs(list) do
        local name = type(p) == "table" and p.name or nil
        if type(name) ~= "string" or not allow[string.lower(name)] then return tostring(name or "?") end
    end
    return nil
end

local function xf_scan(items)
    local want, first, total = {}, nil, 0
    for _, id in ipairs(items) do want[id] = true end
    for _, i in ipairs(core.inventory.get_all_items() or {}) do
        if want[i.id] and not i.is_protected and type(i.count) == "number" and i.count > 0 and type(i.position) == "number" and i.position > 0 then
            total = total + i.count
            first = first or i
        end
    end
    return first, total
end

local function play_dropxfer(cmd)
    if type(cmd.items) ~= "table" or type(cmd.x) ~= "number" or type(cmd.y) ~= "number" then return end
    local x = st.x
    if not x or x.id ~= cmd.id then
        x = { id = cmd.id, state = "wait", n = 0, drops = 0, tx = cmd.x, ty = cmd.y, next_at = 0, same = 0 }   -- the spot is fixed at the start: the tower may step around while it picks up
        st.x = x
        log("dropxfer: start, spot x=" .. tostring(cmd.x) .. " y=" .. tostring(cmd.y))
    end
    if x.done then return end
    local t = now_ms()
    if type(core.inventory) ~= "table" or type(core.inventory.change_slot_position) ~= "function" or type(core.inventory.get_all_items) ~= "function" then
        return xf_end(x, "failed", "no_api")
    end
    local player, map = core.object_manager.get_local_player(), core.object_manager.get_current_map()
    if not player or not player:is_valid() or not map or not map:is_valid() then return end
    if map:get_id() ~= cmd.map or core.get_channel_id() ~= cmd.ch then
        x.state, x.why, x.clear_at = "wait", "not_same_map", nil
        return
    end
    local allow = {}
    for _, n in ipairs(type(cmd.allow) == "table" and cmd.allow or {}) do
        if type(n) == "string" then allow[string.lower(n)] = true end
    end
    local who = xf_stranger(map, allow)
    if who then                                          -- a dropped item is anyone's: never while somebody else is on the map
        local why = "stranger:" .. who
        if x.why ~= why then log("dropxfer: waiting, someone else is on the map (" .. who .. ")") end
        x.state, x.why, x.clear_at = "wait", why, nil
        return
    end
    x.clear_at = x.clear_at or t
    if t - x.clear_at < XF_CLEAR_MS then
        x.state, x.why = "wait", nil
        return
    end
    local ok, pos = pcall(player.get_position, player)
    if not ok or type(pos) ~= "table" then return end
    if math.abs(pos.x - x.tx) > XF_NEAR_X then
        x.move_t0 = x.move_t0 or t
        if t - x.move_t0 > XF_REACH_MS then return xf_end(x, "failed", "cannot_reach") end
        x.state, x.why = "moving", nil
        if t - (x.move_at or -1e9) >= 3000 then
            x.move_at = t
            pcall(core.input.move_x, x.tx)
        end
        return
    end
    if math.abs(pos.y - x.ty) > XF_NEAR_Y then return xf_end(x, "failed", "not_same_level") end
    x.move_t0 = nil
    if t < x.next_at then return end
    x.next_at = t + XF_DROP_MS
    local it, total = xf_scan(cmd.items)
    x.total0 = x.total0 or total
    x.n = x.total0 - total                               -- what left the bag so far
    if not it then return xf_end(x, "done") end
    local key = tostring(it.tab_id) .. ":" .. tostring(it.position) .. ":" .. tostring(it.count)
    if key == x.last_key then
        x.same = x.same + 1
        if x.same >= 6 then return xf_end(x, "failed", "drop_refused") end      -- the same stack is still there after 6 requests
    else
        x.same = 0
    end
    x.last_key = key
    x.state, x.why = "dropping", nil
    x.drops = x.drops + 1
    local sent = pcall(core.inventory.change_slot_position, it.tab_id, it.position, 0, it.count)   -- slot 0 = drop
    if not sent then return xf_end(x, "failed", "drop_refused") end
end

---------------------------------------------------------------- 메소 이전 (shopxfer): buy from the tower's FM shop until only `keep` is left
-- The tower opens its personal shop by hand (the SDK has no function that opens one) and lists items at the prices it wants. The
-- worker, on the same channel and map, enters that shop (core.player_shop.enter) and buys one bundle at a time of the dearest row
-- it can pay without going below `keep` (core.player_shop.buy), until nothing fits. Meso go to the shop owner by the game itself.
local SX_GAP_MS = 1500
local function sx_end(x, state, why)
    x.state, x.why, x.done = state, why, true
    pcall(function() if core.player_shop.is_open() then core.player_shop.close() end end)
    log("shopxfer " .. state .. (why and (": " .. why) or "") .. " (" .. tostring(x.n) .. " meso, " .. tostring(x.drops) .. " buys)")
end

local function play_shopxfer(cmd)
    if type(cmd.target) ~= "string" or cmd.target == "" then return end
    local x = st.x
    if not x or x.id ~= cmd.id then
        x = { id = cmd.id, state = "wait", n = 0, drops = 0, next_at = 0, misses = 0, enters = 0, same = 0 }
        st.x = x
        log("shopxfer: start, shop of " .. cmd.target)
    end
    if x.done then return end
    local ps = core.player_shop
    if type(ps) ~= "table" or type(ps.get_shops) ~= "function" or type(ps.enter) ~= "function" or type(ps.buy) ~= "function" or type(ps.get_items) ~= "function" then
        return sx_end(x, "failed", "no_api")
    end
    local player, map = core.object_manager.get_local_player(), core.object_manager.get_current_map()
    if not player or not player:is_valid() or not map or not map:is_valid() then return end
    if map:get_id() ~= cmd.map or core.get_channel_id() ~= cmd.ch then
        x.state, x.why = "wait", "not_same_map"
        return
    end
    local ok, meso = pcall(player.get_meso, player)
    if not ok or type(meso) ~= "number" then return end
    x.meso0 = x.meso0 or meso
    x.n = math.max(0, x.meso0 - meso)                    -- what went to the tower so far
    local t = now_ms()
    if t < x.next_at then return end
    x.next_at = t + SX_GAP_MS
    local want = string.lower(cmd.target)
    if not ps.is_open() then
        if x.entered_at and t - x.entered_at < 6000 then x.state, x.why = "entering", nil; return end
        local id
        for _, s in ipairs(ps.get_shops() or {}) do
            if type(s) == "table" and type(s.owner) == "string" and string.lower(s.owner) == want then id = s.id; break end
        end
        if not id then
            x.misses = x.misses + 1
            if x.misses >= 10 then return sx_end(x, "failed", "no_shop") end
            x.state, x.why = "wait", "no_shop"
            return
        end
        if x.enters >= 4 then return sx_end(x, "failed", "cannot_enter") end
        x.enters, x.entered_at, x.state, x.why = x.enters + 1, t, "entering", nil
        pcall(ps.enter, id)
        return
    end
    local info = type(ps.get_info) == "function" and ps.get_info() or nil
    if info and type(info.owner) == "string" and string.lower(info.owner) ~= want then return sx_end(x, "failed", "wrong_shop") end
    local budget, best = meso - (type(cmd.keep) == "number" and cmd.keep or 0), nil
    for _, it in ipairs(ps.get_items() or {}) do
        if type(it) == "table" and type(it.price) == "number" and it.price > 0 and type(it.bundles) == "number" and it.bundles > 0
                and type(it.slot) == "number" and it.price <= budget and (not best or it.price > best.price) then
            best = it
        end
    end
    if not best then return sx_end(x, "done") end      -- nothing more fits without going below `keep`
    if x.last_meso == meso then x.same = x.same + 1 else x.same = 0 end
    if x.same >= 4 then return sx_end(x, "failed", "buy_refused" .. (x.last_err and (":" .. tostring(x.last_err)) or "")) end
    local okb, sent, err = pcall(ps.buy, best.slot, 1)
    x.last_meso = meso
    if okb then x.last_err = err else x.last_err = "error" end
    if okb and sent == false and (err == "inventory_full" or err == "restricted" or err == "own_shop") then return sx_end(x, "failed", err) end
    x.drops, x.state, x.why = x.drops + 1, "buying", nil
end

-- tower: while the server says a drop transfer runs, pick up what lies nearby (a step of at most 150 px towards a drop, never further)
local function tower_loot(stage)
    if ROLE ~= "tower" or stage ~= core.stage.FIELD or now_ms() >= st.loot_until then return end
    if not due("loot", 500) then return end
    local player, map = core.object_manager.get_local_player(), core.object_manager.get_current_map()
    if not player or not player:is_valid() or not map or not map:is_valid() then return end
    local ok, pos = pcall(player.get_position, player)
    if not ok or type(pos) ~= "table" then return end
    local best, bd = nil, 151
    local okd, drops = pcall(map.get_drops, map)
    for _, d in ipairs(okd and type(drops) == "table" and drops or {}) do
        local p = type(d) == "table" and d.position or nil
        if type(p) == "table" and math.abs(p.y - pos.y) <= 80 and math.abs(p.x - pos.x) < bd then best, bd = p, math.abs(p.x - pos.x) end
    end
    if best and bd > 20 then
        if due("loot_move", 2000) then pcall(core.input.move_x, best.x) end
        return
    end
    pcall(core.input.loot)
end

local function act(stage)
    local cmd = st.cmd
    if not cmd then return end
    if ROLE == "tower" then return end             -- the tower keeps running: no close, no logout, no account switch, no character work
    local a = cmd.action
    if a ~= "finish" then st.finishing = false end
    if a ~= "switch" then st.sw_sent = nil end
    if a ~= "gather" and st.g then gather_end() end
    if a ~= "dropxfer" and a ~= "shopxfer" and st.x and not st.x.done then xf_end(st.x, "failed", "stopped") end
    if a == "finish" then
        do_finish(cmd)
    elseif a == "switch" then
        do_switch(cmd)
    elseif a == "level" or a == "rest" then
        park_login_slot()
        if stage == core.stage.LOGIN then st.field_since, st.field_enters, st.field_keyup, st.wrong_seen = nil, 0, nil, nil end
        if (stage ~= core.stage.FIELD) and due("stage_diag", 15000) then      -- why nothing happens at the login screen: one line per 15 s
            local okd, info = pcall(function()
                local as = core.autochar and core.autochar.get_status and core.autochar.get_status() or nil
                return "stage=" .. tostring(st.stage_names[stage] or stage) .. " step=" .. tostring(core.login.get_step()) ..
                    " empty=" .. tostring(core.login.get_empty_slot_count()) .. " chars=" .. tostring(core.login.get_char_count()) ..
                    " needCreate=" .. tostring(cmd.needCreate) .. " autochar=" .. tostring(as and as.request or "n/a") .. " ambient=" .. tostring(as and as.enabled) ..
                    " state=" .. tostring(st.create_state) .. " cc=" .. tostring(st.cc and st.cc.phase) ..
                    " profile=" .. tostring((core.profiles.get_active() or {}).name) ..
                    " autologin=" .. tostring(type(core.get_setting) == "function" and select(2, pcall(core.get_setting, "autos.auto_login.enabled"))) ..
                    "/" .. tostring(type(core.get_setting) == "function" and select(2, pcall(core.get_setting, "autos.auto_login.char_index")))
            end)
            log("login: " .. tostring(info))
        end
        if stage == core.stage.LOGIN then play_login(cmd)
        elseif stage == core.stage.FIELD then play_field(cmd) end
    elseif a == "gather" then
        if stage == core.stage.FIELD then play_gather(cmd) end      -- any other stage (loading, login, cash shop): wait
    elseif a == "dropxfer" then
        if stage == core.stage.FIELD then play_dropxfer(cmd) end
    elseif a == "shopxfer" then
        if stage == core.stage.FIELD then play_shopxfer(cmd) end
    end
end

---------------------------------------------------------------- fleet: launch other sessions on this PC
local function run_ops()
    if not st.op_cur then
        if #st.ops == 0 or not due("op", 1100) then return end   -- Violet: 5 requests at once, then 1 per second
        st.op_cur = table.remove(st.ops, 1)
        st.op_cur.stage, st.op_cur.t = "start", now_ms()
    end
    local o = st.op_cur
    if now_ms() - o.t > 45000 then return finish_op(false, "controller_timeout") end
    if o.op == "create" then
        if o.stage == "start" then
            log("create op: " .. tostring(o.name or o.login))
            for _, p in ipairs(core.game_profiles.list() or {}) do        -- already there (e.g. an earlier timeout that went through)
                if same_name(p.name, o.name or o.login) then
                    o.new_id = p.id
                    log("profile already exists: " .. tostring(p.name) .. " id=" .. tostring(p.id) .. " (skipped)")
                    return finish_op(true)
                end
            end
            o.stage = "mkprofile"
            local px = o.proxy
            if px then
                for _, x in ipairs(core.game_profiles.proxies() or {}) do
                    if x.ip == px.ip and x.port == px.port then o.proxy_id = x.id break end
                end
                if not o.proxy_id then
                    local opts = { name = px.ip .. ":" .. tostring(px.port), type = px.type or "socks5", ip = px.ip, port = px.port }
                    if px.user and px.user ~= "" then opts.username, opts.password = px.user, px.pw or "" end
                    local req, why = core.game_profiles.create_proxy(opts)
                    if not req then return finish_op(false, why) end
                    o.stage, o.req = "mkproxy", req
                    return
                end
            end
        end
        if o.stage == "mkprofile" then
            local opts = { email = o.email, password = o.password, name = o.name or o.login, proxy_id = o.proxy_id or 0 }
            if o.settings and o.settings ~= "" then        -- pin a settings profile (core.profiles) by name
                local found
                for _, sp in ipairs(core.profiles.list() or {}) do
                    if same_name(sp.name, o.settings) then found = sp.id break end
                end
                if not found then
                    local names = {}
                    for _, sp in ipairs(core.profiles.list() or {}) do names[#names + 1] = '"' .. tostring(sp.name) .. '"' end
                    log("settings profile \"" .. tostring(o.settings) .. "\" not found; available: " .. table.concat(names, ", "))
                    return finish_op(false, "settings_profile_not_found", o.settings)
                end
                opts.settings_profile_id = found
            end
            local req, why = core.game_profiles.create(opts)
            if not req then return finish_op(false, why) end
            o.stage, o.req = "creating", req
        end
        return
    end
    if o.op == "proxy" then
        local px = o.proxy
        if o.stage == "start" then
            o.stage = "setproxy"
            for _, x in ipairs(core.game_profiles.proxies() or {}) do
                if x.ip == px.ip and x.port == px.port then o.proxy_id = x.id break end
            end
            if not o.proxy_id then
                local opts = { name = px.ip .. ":" .. tostring(px.port), type = px.type or "socks5", ip = px.ip, port = px.port }
                if px.user and px.user ~= "" then opts.username, opts.password = px.user, px.pw or "" end
                local req, why = core.game_profiles.create_proxy(opts)
                if not req then return finish_op(false, why) end
                o.stage, o.req = "mkproxy", req
                return
            end
        end
        if o.stage == "setproxy" then
            local prof = core.game_profiles.get(o.profile)
            if prof and prof.running then return finish_op(false, "running") end      -- never under a running game
            if prof and prof.proxy_id == o.proxy_id then return finish_op(true) end
            local req, why = core.game_profiles.update(o.profile, { proxy_id = o.proxy_id })
            if not req then return finish_op(false, why) end
            o.stage, o.req = "updating", req
        end
        return
    end
    if o.op == "delete" then
        if o.stage ~= "start" then return end
        if core.game_profiles.list() == nil then return finish_op(false, "busy") end   -- no list yet: "missing" would mean nothing
        local prof = core.game_profiles.get(o.profile)
        if not prof then return finish_op(false, "not_found") end                 -- already gone (the server treats this as done)
        if not same_name(prof.name, o.name) then return finish_op(false, "name_mismatch") end   -- the id now belongs to another profile: hands off
        if prof.running or prof.is_current then return finish_op(false, "running") end
        local req, why = core.game_profiles.delete(o.profile)
        if not req then return finish_op(false, why) end
        o.stage, o.req = "deleting", req
        return
    end
    if o.op == "update" then
        if o.stage ~= "start" then return end
        if core.game_profiles.list() == nil then return finish_op(false, "busy") end   -- no list yet: nothing can be checked
        local prof = core.game_profiles.get(o.profile) or extra_profile(o.profile)    -- past the 512 cut: from the saved accounts list
        if not prof then return finish_op(false, "not_found") end
        local ch, want, n = {}, o.changes, 0
        local named = want.name ~= nil and prof.name == (o.after or want.name)       -- the new name is already there (an earlier try went through)
        if not named and not same_name(prof.name, o.expect) then return finish_op(false, "name_mismatch") end   -- the id is another profile now: hands off
        if prof.running or prof.is_current then return finish_op(false, "running") end                         -- never under a running game
        if want.name ~= nil and not named and prof.name ~= want.name then ch.name = want.name; n = n + 1 end
        if want.proxy_id ~= nil and (prof.proxy_id or 0) ~= want.proxy_id then ch.proxy_id = want.proxy_id; n = n + 1 end
        if want.settings_profile_id ~= nil and (prof.settings_profile_id or 0) ~= want.settings_profile_id then
            ch.settings_profile_id = want.settings_profile_id; n = n + 1
        end
        if n == 0 then return finish_op(true) end                                    -- everything asked is already in place: nothing is sent
        local req, why = core.game_profiles.update(o.profile, ch)                    -- only the fields that differ
        if not req then return finish_op(false, why) end
        o.stage, o.req = "updating", req
        return
    end
    if o.stage ~= "start" then return end
    local prof = core.game_profiles.get(o.profile)
    if prof and prof.running then return finish_op(true) end
    if o.proxyId and not o.proxy_done and prof and prof.proxy_id ~= o.proxyId then
        local req, why = core.game_profiles.update(o.profile, { proxy_id = o.proxyId })
        if not req then return finish_op(false, why) end
        o.stage, o.req = "proxy", req
        return
    end
    log("launching profile " .. tostring(o.profile) .. (prof and (" (" .. tostring(prof.name) .. ")") or " (not in Violet's list)"))
    local req, why = core.game_profiles.launch(o.profile)
    if not req then return finish_op(false, why) end
    o.stage, o.req = "launch", req
end

local function flush_outbox()
    local item = st.outbox[1]
    if item and report(item) then table.remove(st.outbox, 1) end
end

---------------------------------------------------------------- main loop
local seeded = false
local function tick(stage)
    if not seeded then seeded = true; pcall(function() math.randomseed(math.floor((core.get_update_time() or 0) % 2147483647)) end) end
    local prev = clock_t
    clock_t = read_clock()
    if prev and clock_t < prev - 2000 then               -- the clock went back: forget every "last time", or nothing would be sent for as long as it was ahead
        st.inflight, st.inflight_at, st.last_hello, st.last_hb = false, 0, -1e9, -1e9
        st.due, st.last_logged, st.g, st.rehello_at = {}, {}, nil, nil
        st.g_ch_last, st.g_rush_last = -1e9, -1e9
        log("clock went back (" .. tostring(prev - clock_t) .. " ms): timers restarted")
    end
    local t = now_ms()
    if not st.account then
        if due("identify", 3000) then identify() end
        if not st.account then
            log_once("noid", FLEET and "waiting for this game's launcher profile (core.game_profiles.get_current) - start the game from a saved profile"
                or "waiting for this game's account (core.login.get_accounts) ...", 60000)
            return
        end
    end
    local again = st.rehello_at ~= nil and t >= st.rehello_at and #st.outbox == 0 and #st.ops == 0 and st.op_cur == nil
    if not st.sent_hello or t - st.last_hello >= HELLO_MS or again then
        if send_hello(stage) then st.sent_hello, st.last_hello, st.last_hb, st.rehello_at = true, t, t, nil end
    elseif #st.outbox > 0 then
        flush_outbox()
    elseif t - st.last_hb >= HEARTBEAT_MS then
        if send_heartbeat(stage) then st.last_hb = t end
    end
    if FLEET then run_ops() end
    tower_loot(stage)
    act(stage)
end

-- Packets at the login screens: READ ONLY. Nothing is ever sent or blocked (always true). Opcodes and layouts as Name Check Click
-- 3.8 reads them: out 0x0079 log in a character (int, name), out 0x0081 name check (name), out 0x008A create (name, 14 bytes, STR DEX
-- INT LUK as ints), in 0x0013 name check answer (name, code: 0x00 free, 0x7A taken, 0x79 / 0x7B refused, 0x7C too quick), in 0x0014
-- character made.
function on_packet_send(packet)
    pcall(function()
        local op = packet:get_opcode()
        if op == 0x0079 then
            packet:set_offset(4); packet:decode_4()
            st.pk.login = { name = packet:decode_string(), t = now_ms() }
            local want = st.cmd and st.cmd.charName                 -- the game asks to log in a character: the right one?
            if want and want ~= "" and not same_name(st.pk.login.name, want) then
                log("login: the game logs in " .. tostring(st.pk.login.name) .. ", not " .. tostring(want) .. " (it is logged out again in the field)")
            else
                log("login: the game logs in " .. tostring(st.pk.login.name))
            end
        elseif op == 0x0081 then
            packet:set_offset(4)
            st.pk.check_sent = { name = packet:decode_string(), t = now_ms() }
        elseif op == 0x008A then
            packet:set_offset(4)
            local name = packet:decode_string()
            packet:decode_buffer(14)
            st.pk.create_sent = { name = name, st = { packet:decode_4(), packet:decode_4(), packet:decode_4(), packet:decode_4() }, t = now_ms() }
            st.pk.check_sent = { name = name, t = now_ms() }
        end
    end)
    return true
end

function on_packet_recv(packet)
    pcall(function()
        local op = packet:get_opcode()
        if op == 0x0013 then
            local name = packet:decode_string()
            st.pk.name_check = { name = name, code = packet:decode_1(), t = now_ms() }
        elseif op == 0x0014 then
            st.pk.created_t = now_ms()
        end
    end)
    return true
end

function on_tick(stage)
    -- a callback that raises is removed until reload, so never let an error escape
    local ok, err = pcall(tick, stage)
    if not ok then log_once("tick", "error: " .. tostring(err), 10000) end
end

function on_unload(reason)
    st.cmd, st.g = nil, nil
    -- Why the script stops, in the console and (best effort, no answer is awaited) in the dashboard's event log. "disabled" after a
    -- settings profile switch means: the profile that was activated has this script switched off (scripts are on/off per settings profile).
    local ok, ap = pcall(core.profiles.get_active)
    local pname = ok and type(ap) == "table" and ap.name or nil
    log("script stops: " .. tostring(reason) .. (pname and (" (active settings profile: " .. tostring(pname) .. ")") or ""))
    if reason == "reload" or not st.account then return end
    pcall(function()
        core.http.post(SERVER .. API .. "/report", json.encode({ event = "unload", reason = tostring(reason), profile = pname, account = st.account.id,
            pc = FLEET and PC_SEND or nil, ctl = FLEET and CTL or nil, role = FLEET and ROLE or nil }),
            "application/json", { ["Authorization"] = "Bearer " .. TOKEN }, function() end)
    end)
end
