plugin = {
    name = "Farm Controller",
    version = "0.5.2",
    author = "VXNQR",
    description = "Account cycle controller: create char, job profile, level to target, WAIT, switch account. Reports to the local dashboard.",
    load = true,
}

-- ============================ CONFIG ============================
local SERVER        = "https://hcw.up.railway.app"        -- the CW dashboard (Railway); http://127.0.0.1:8787 when run locally
local TOKEN         = "PASTE_PROXYCHECK_TOKEN"            -- same value as the PROXYCHECK_TOKEN service variable
local PC_ID         = 0                                   -- 0 = old mode (one client switches accounts); 1, 2, 3 ... = fleet mode: this PC's number;
                                                         -- -1 = fleet mode without a number (worker files): the server finds the PC from the account's seat
local HEARTBEAT_MS  = 5000
local HELLO_MS      = 60000
local HTTP_TIMEOUT  = 15000
local RETRY_MS      = 10000
local ROLE          = "worker"                            -- "worker" = a farm session (follows the server's commands, closes when told).
                                                         -- "tower"  = the game that only reads/edits profiles for the dashboard: it NEVER follows
                                                         -- finish / switch / level / rest commands, so the server cannot close it. Set "tower" on the tower's script only.
local CTL           = 8                                   -- what this script can do, told to the server: 2 = knows the `update` op, 3 = also the `gather` action,
                                                         -- 4 = also the `tradetest` action; the tower reports its own position (집결 can follow it);
                                                         -- 5 = also the `dropxfer` action, x / y in the position, and a tower that picks up when told to;
                                                         -- 6 = dropxfer can also drop meso (through the game's own "how many will you drop" window);
                                                         -- 7 = reports its meso and its bag (보유 현황)
                                                         -- 8 = the bag report also counts the items the server lists by name, and says what
                                                         --     the documented fields tell about an equip (option lines, scrolls that worked)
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
-- the ids the server asks for. Sent when those counts changed or the server asks. Nothing else of the bag is sent.
-- Command `gather` (dashboard: 집결): go to the given channel (core.change_channel) and map (core.rusher.rush); nothing else is changed, no other auto is touched.
-- Command `tradetest` (dashboard: 거래창 시험): ask the tower for a trade, try core.trade.put_item / put_meso once, report the API's answer and
-- Command `dropxfer` (dashboard: 드롭 이전): walk to the tower's spot and drop the named items (core.inventory.change_slot_position to
-- slot 0) until none is left; the tower picks them up (core.input.loot). Nothing is dropped while map:get_players() shows a character
-- that is not one of the dashboard's own games. Meso (when asked): the game's own windows are operated like a player does, with core.game_ui
-- (key I opens the item inventory, the meso button, the amount typed with key taps into the "How many will you drop?" box, Enter). No packet is built or sent by this script.
-- cancel the trade. Nothing is accepted and nothing is handed over. The tower only auto-accepts that one character (core.trade.allowlist).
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
    tt = nil,                              -- trade-window test in progress: { id, step, t0, res, req_n, req_at, open, done }
    allow_key = nil,                       -- tower: the allowlist this script last set (as one string)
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

-- The tower: character names the server allows to open a trade with it (the one being tested); core.trade.allowlist accepts only those.
local function apply_allow(names)
    local list, seen = {}, {}
    for _, n in ipairs(names) do
        if type(n) == "string" and n ~= "" and not seen[n] and #list < 5 then seen[n] = true; list[#list + 1] = n end
    end
    table.sort(list)
    local key = table.concat(list, "|")
    if key == st.allow_key then return end
    if type(core.trade) ~= "table" or type(core.trade.allowlist) ~= "table" then return end
    pcall(core.trade.allowlist.clear)
    for _, n in ipairs(list) do pcall(core.trade.allowlist.add, n) end
    st.allow_key = key
    log("trade allowlist: " .. (key == "" and "(empty)" or key))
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
        if ok and ROLE == "tower" and type(data) == "table" and type(data.allow) == "table" then apply_allow(data.allow) end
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
        local ok, classes = pcall(core.autochar.get_classes)
        local body = {
            pc = PC_SEND, current = st.account.id, profiles = profs, proxies = proxies, settingsProfiles = settings, settingsList = slist,
            classes = ok and classes or {}, stage = stage_name(stage), ctl = CTL, role = ROLE,
            profilesCut = (plist and plist[1] and plist[1].truncated) and true or nil,   -- Violet cut the list (more than 512)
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
    local ok, classes = pcall(core.autochar.get_classes)
    local body = {
        current = st.account.id, accounts = accounts, proxies = proxies, profiles = profiles,
        classes = ok and classes or {}, stage = stage_name(stage),
    }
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
    local tt = st.tt
    if tt and st.cmd and st.cmd.action == "tradetest" then body.tradetest = { id = tt.id, st = tt.step, res = tt.res, open = tt.open } end
    local x = st.x
    if x and st.cmd and st.cmd.action == "dropxfer" then body.xfer = { id = x.id, st = x.state, why = x.why, n = x.n, drops = x.drops, meso = x.meso, dump = x.dump, step = x.step } end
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
            local empty = core.login.get_empty_slot_count()
            if empty ~= nil and empty <= 0 then
                report_error("no_slot", "no empty character slot")
                return
            end
            if not cmd.class then
                report_error("bad_class", "server sent no class")
                return
            end
            local ok, err = core.autochar.create({ class = cmd.class })
            if ok then
                st.create_state = "started"
                log("creating character, class " .. tostring(cmd.class))
            else
                report_error("bad_class", "create failed: " .. tostring(err))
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

local function find_profile(name)
    for _, p in ipairs(core.profiles.list() or {}) do
        if same_name(p.name, name) then return p.name end
    end
    return nil
end

local function play_login(cmd)
    if core.login.get_step() ~= 2 then return end   -- world/channel select and char creation steps belong to Auto Login / Auto Char
    if cmd.action == "level" and cmd.needCreate then
        create_flow(cmd)
        return
    end
    if st.created_name or st.create_state then      -- server acknowledged the new character
        st.created_name, st.create_state = nil, nil
        core.autochar.cancel()
    end
    if not cmd.charName or cmd.charName == "" then
        report_error("no_char", "no character known for this account")
        return
    end
    ensure_char(cmd.charName)
end

local function play_field(cmd)
    local player = core.object_manager.get_local_player()
    if not player or not player:is_valid() then return end
    local name = player:get_name()

    if cmd.action == "level" and cmd.needCreate then
        if due("logout", RETRY_MS) then core.logout() end   -- go to char select to create a new character
        return
    end
    if cmd.charName and cmd.charName ~= "" and not same_name(name, cmd.charName) then
        if due("switch_char", RETRY_MS) then core.login.switch_character(cmd.charName) end
        return
    end
    if st.created_name or st.create_state then
        st.created_name, st.create_state = nil, nil
        core.autochar.cancel()
    end

    local want = cmd.profile
    if want then
        local ap = core.profiles.get_active()
        if not ap or not same_name(ap.name, want) then
            local exact = find_profile(want)
            if not exact then
                report_error("profile_missing", "settings profile '" .. want .. "' not found")
                return
            end
            if due("profile", 8000) then core.profiles.switch(exact) end
            return
        end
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

---------------------------------------------------------------- 거래창 시험 (trade window test): put_item / put_meso on Classic?
local function tt_try(fn, ...)
    if type(fn) ~= "function" then return { missing = true, ok = false } end       -- the function does not exist on this client
    local r = { pcall(fn, ...) }
    if not r[1] then return { raised = true, ok = false, err = tostring(r[2]):sub(1, 160) } end
    return { ok = r[2] == true, err = r[3] ~= nil and tostring(r[3]):sub(1, 160) or nil }
end

local function tt_end(s, step, why)
    s.step, s.done = step, true
    if why then s.res.reason = { ok = false, err = why } end
    if type(core.trade) == "table" and type(core.trade.is_open) == "function" and core.trade.is_open() then
        s.res.cancel = tt_try(core.trade.cancel)                                    -- the test never completes a trade
    end
    log("tradetest " .. step .. (why and (": " .. why) or ""))
end

local function play_tradetest(cmd)
    if type(core.trade) ~= "table" then return end
    local s = st.tt
    if not s or s.id ~= cmd.id then
        s = { id = cmd.id, step = "start", t0 = now_ms(), res = {}, req_n = 0, req_at = -1e9, open = false }
        st.tt = s
    end
    if s.done then return end
    local t = now_ms()
    s.open = core.trade.is_open() and true or false
    if t - s.t0 > 60000 then return tt_end(s, "timeout", "timeout") end
    if s.step == "start" then
        if s.open then s.step = "open"; return end
        if t - s.req_at < 8000 then return end
        if s.req_n >= 3 then return tt_end(s, "failed", "trade_not_opened") end
        s.req_n, s.req_at = s.req_n + 1, t
        s.res.request = tt_try(core.trade.request, cmd.target)
        log("tradetest: trade request to " .. tostring(cmd.target) .. " (try " .. tostring(s.req_n) .. ")")
    elseif s.step == "open" then
        if not s.open then return tt_end(s, "failed", "trade_closed") end
        s.res.item = tt_try(core.trade.put_item, cmd.tab, cmd.pos, cmd.count)
        if cmd.meso and cmd.meso > 0 then s.res.meso = tt_try(core.trade.put_meso, cmd.meso) end
        s.step, s.wait_at = "check", t
    elseif s.step == "check" then
        if t - s.wait_at < 2500 then return end          -- the window answers a moment later
        tt_end(s, "done")
    end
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

-- ---- meso: there is no SDK function that drops meso, so the game's own windows are used (core.game_ui), like a player would.
-- As few calls as possible, one per pass, and until the first drop went through each step is ANNOUNCED first (console line + the
-- step name in the report) and carried out some seconds later: if the game closes on a call, the last step named is the one.
local XF_SLOW_MS, XF_FAST_MS = 6000, 500

local function xf_call(obj, name, ...)                   -- obj:name(...) that never raises; nil when it cannot be called
    local f = obj and obj[name]
    if type(f) ~= "function" then return nil end
    local ok, a = pcall(f, obj, ...)
    if ok then return a end
    return nil
end

local function xf_ui(name, ...)                          -- core.game_ui.name(...) that never raises
    local f = core.game_ui[name]
    if type(f) ~= "function" then return nil end
    local ok, a = pcall(f, ...)
    if ok then return a end
    return nil
end

-- what was found, for the dashboard (sent only when the meso drop gives up): the windows by kind / type / artwork / size. No control is read here.
local function xf_dump(m)
    local out = {}
    for i, w in ipairs(xf_ui("get_windows") or {}) do
        if i > 20 then break end
        local size, wp = xf_call(w, "get_size") or {}, xf_call(w, "get_position") or {}
        out[#out + 1] = tostring(xf_call(w, "get_kind")) .. " ui=" .. tostring(xf_call(w, "get_ui_type")) .. " res=" .. tostring(xf_call(w, "get_resource_path"))
            .. " at " .. tostring(wp.x) .. "," .. tostring(wp.y) .. " " .. tostring(size.width) .. "x" .. tostring(size.height)
    end
    out[#out + 1] = "inventory found: " .. tostring(m.invw ~= nil) .. " · buttons: " .. tostring(m.btn_info or "-") .. " · focus after click: " .. tostring(m.focus_info or "-")
    return string.sub(table.concat(out, "\n"), 1, 3500)
end

local function xf_fail_dump(x, why)
    x.dump = xf_dump(x.m or {})
    return xf_end(x, "failed", why)
end

local function xf_meso(x, cmd, player, t)
    if type(core.game_ui) ~= "table" or type(core.game_ui.find_window) ~= "function" or type(core.game_ui.get_focused_control) ~= "function"
        or type(player.get_meso) ~= "function" then
        return xf_end(x, "failed", "no_api")
    end
    local okb, bal = pcall(player.get_meso, player)
    if not okb or type(bal) ~= "number" then return end
    local m = x.m
    if not m then
        m = { start = bal, tries = 0, inv_tries = 0, phase = "inv", next_at = 0 }
        x.m = m
    end
    x.meso = math.max(0, m.start - bal)                  -- what left the purse so far
    x.state, x.why = "dropping", nil
    local unit = type(cmd.unit) == "number" and cmd.unit >= 1 and math.floor(cmd.unit) or 10000
    local left = bal - (type(cmd.keep) == "number" and cmd.keep > 0 and math.floor(cmd.keep) or 0)
    if m.phase ~= "wait" and left <= 0 then return xf_end(x, "done") end
    if t < m.next_at then return end
    local gap = m.ok_once and XF_FAST_MS or XF_SLOW_MS
    if not m.ok_once and m.announced ~= m.phase then      -- say it first, do it one gap later
        m.announced = m.phase
        x.step = m.phase
        m.next_at = t + gap
        log("dropxfer meso: next step = " .. m.phase)
        return
    end
    m.next_at = t + XF_FAST_MS
    x.step = m.phase
    local function go(phase) m.phase, m.announced = phase, nil end

    if m.phase == "inv" then                             -- the item inventory window
        local w = xf_ui("find_window", { kind = "ui_window", resource = "Item" })
        local size = w and xf_call(w, "get_size") or nil
        if w and type(size) == "table" and type(size.height) == "number" then
            m.invw, m.inv_h = w, size.height
            return go("focus0")
        end
        m.inv_tries = m.inv_tries + 1
        if m.inv_tries > 3 then return xf_fail_dump(x, "no_inventory") end
        return go("key")
    elseif m.phase == "key" then
        pcall(core.input.press_key, 0x49)                -- I: the item inventory (the game's default key)
        return go("inv")
    elseif m.phase == "focus0" then                      -- which text box has the keyboard BEFORE the click (the chat box, if someone is typing)
        if xf_call(m.invw, "is_valid") ~= true then m.invw = nil; return go("inv") end
        local f = xf_ui("get_focused_control")
        m.f0 = f and xf_call(f, "get_handle") or nil
        return go(m.btn_done and "click" or "button")
    elseif m.phase == "button" then                      -- the coin button: the button in the bottom-left corner of the inventory
        local wp, n = xf_call(m.invw, "get_position"), 0
        for _, c in ipairs(xf_call(m.invw, "find_controls", { type = "button" }) or {}) do
            n = n + 1
            local p = xf_call(c, "get_position")
            if not m.btn and type(p) == "table" and type(p.x) == "number" and type(p.y) == "number" then
                local cands = { p }
                if type(wp) == "table" and type(wp.x) == "number" then cands[2] = { x = p.x - wp.x, y = p.y - wp.y } end
                for _, r in ipairs(cands) do
                    if r.x >= 0 and r.x <= 45 and r.y >= m.inv_h - 45 and r.y <= m.inv_h then m.btn = c end
                end
            end
        end
        m.btn_done, m.btn_info = true, tostring(n) .. " found, coin " .. (m.btn and "matched" or "not matched")
        return go("click")
    elseif m.phase == "click" then
        if m.btn and xf_call(m.btn, "is_valid") == true then xf_call(m.btn, "click")
        else xf_call(m.invw, "click_at", 13, m.inv_h - 14) end   -- no such control: the window draws the coin itself
        m.focus_tries = 0
        return go("focus1")
    elseif m.phase == "focus1" then                      -- the amount box: the text box that got the keyboard AFTER the click
        local f = xf_ui("get_focused_control")
        local h, kind = f and xf_call(f, "get_handle") or nil, f and xf_call(f, "get_type") or nil
        m.focus_info = tostring(kind) .. (h ~= nil and h == m.f0 and " (same as before)" or "")
        if f and kind == "edit" and h ~= nil and h ~= m.f0 and xf_call(f, "is_read_only") ~= true then
            m.edit = f
            return go("type")
        end
        m.focus_tries = m.focus_tries + 1                -- never typed into a box that already had the keyboard, or into nothing
        if m.focus_tries >= 3 then return xf_fail_dump(x, "no_meso_prompt") end
        return
    elseif m.phase == "type" then                        -- typed like a player (core.input.press_key): Backspace until the box is empty, then the digits
        if not m.keys then
            m.amount = tostring(math.min(unit, left))
            m.keys, m.key_i = {}, 0
            for _ = 1, 12 do m.keys[#m.keys + 1] = 0x08 end
            for i = 1, #m.amount do m.keys[#m.keys + 1] = 0x30 + tonumber(string.sub(m.amount, i, i)) end
        end
        m.key_i = m.key_i + 1
        m.next_at = t + 150                              -- one key per pass
        if m.key_i <= #m.keys then
            pcall(core.input.press_key, m.keys[m.key_i])
            return
        end
        m.keys = nil
        return go("check")
    elseif m.phase == "check" then                       -- the box must show exactly the amount, or nothing is confirmed
        local text = string.gsub(tostring(xf_call(m.edit, "get_text") or ""), "[,%s]", "")
        m.focus_info = tostring(m.focus_info) .. " text='" .. string.sub(text, 1, 16) .. "' wanted " .. tostring(m.amount)
        if text ~= m.amount then
            pcall(core.input.press_key, 0x1B)            -- Esc: close the prompt
            return xf_fail_dump(x, "meso_prompt")
        end
        return go("enter")
    elseif m.phase == "enter" then
        pcall(core.input.press_key, 0x0D)                -- Enter = OK
        m.before, m.sent_at, m.edit = bal, t, nil
        m.next_at = t + XF_FAST_MS
        return go("wait")
    elseif m.phase == "wait" then
        m.next_at = t + XF_FAST_MS
        if bal < m.before then
            m.ok_once, m.tries = true, 0
            x.drops = x.drops + 1
            x.meso = math.max(0, m.start - bal)
            return go("focus0")
        end
        if t - m.sent_at < 4000 then return end
        m.tries = m.tries + 1
        if m.tries >= 3 then return xf_fail_dump(x, "meso_refused") end
        return go("focus0")
    end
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
    if not it then
        if cmd.meso == true then
            x.next_at = t + 250
            return xf_meso(x, cmd, player, t)
        end
        return xf_end(x, "done")
    end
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
    if a ~= "tradetest" and st.tt and not st.tt.done then tt_end(st.tt, "failed", "stopped") end
    if a ~= "dropxfer" and st.x and not st.x.done then xf_end(st.x, "failed", "stopped") end
    if a == "finish" then
        do_finish(cmd)
    elseif a == "switch" then
        do_switch(cmd)
    elseif a == "level" or a == "rest" then
        if stage == core.stage.LOGIN then play_login(cmd)
        elseif stage == core.stage.FIELD then play_field(cmd) end
    elseif a == "gather" then
        if stage == core.stage.FIELD then play_gather(cmd) end      -- any other stage (loading, login, cash shop): wait
    elseif a == "tradetest" then
        if stage == core.stage.FIELD then play_tradetest(cmd) end
    elseif a == "dropxfer" then
        if stage == core.stage.FIELD then play_dropxfer(cmd) end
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
        local prof = core.game_profiles.get(o.profile)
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
local function tick(stage)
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
