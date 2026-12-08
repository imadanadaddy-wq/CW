plugin = {
    name = "Farm Worker",
    version = "0.10.3",
    author = "VXNQR",
    description = "",
    load = true,
}
local SERVER        = "https://hcw.up.railway.app"
local TOKEN         = "PASTE_PROXYCHECK_TOKEN"
local PC_ID         = -1
local PARK_SLOT     = 6
local LOGIN_BY_CLICKS = true
local CREATE_MODE   = "click"
local STAT_PLAN     = { ["전사"] = { 0, 1 }, ["씨프"] = { 3, 1 }, ["어쌔신"] = { 3, 1 }, ["궁수"] = { 1, 0 } }
local HOME_PROFILE  = "워커"
local SETTLE_MS     = 5000
local SLOT_POS      = "337,392;468,386;654,377"
local NAME_GAP_MS   = 2500
local PROFILE_GRACE_MS = 60000
local HEARTBEAT_MS  = 5000
local HELLO_MS      = 60000
local HTTP_TIMEOUT  = 15000
local RETRY_MS      = 10000
local ROLE          = "worker"
local CTL           = 11
local GATHER_RETRY_MS  = 15000
local GATHER_JITTER_MS = 5000
local GATHER_CH_TRIES  = 6
local GATHER_RUSH_TRIES = 3
local FLEET = PC_ID ~= 0
local PC_SEND = PC_ID >= 1 and PC_ID or nil
local API   = FLEET and "/api/fleet" or "/api/farm"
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
local st = {
    account = nil,
    accounts = nil,
    cmd = nil,
    inflight = false, inflight_at = 0,
    inv_ids = {}, inv_ids_sig = "",
    inv_names = {}, inv_names_sig = "",
    inv_checked = -1e9, inv_sent = -1e9, inv_sig = nil, inv_want = false,
    sent_hello = false, last_hello = -1e9, last_hb = -1e9,
    due = {},
    create_state = nil,
    created_name = nil,
    profile_reported = nil,
    finishing = false,
    sw_sent = nil, sw_sent_at = 0, proxy_req = nil,
    stage_names = nil,
    last_logged = {},
    last_cmd_key = "",
    ops = {}, op_cur = nil, outbox = {},
    rehello_at = nil,
    g_ch_last = -1e9, g_rush_last = -1e9,
    g = nil,
    x = nil,
    loot_until = 0,
    wrong = {},
    pk = {},
    ways = {},
}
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
local function queue_op(op)
    if type(op) ~= "table" then return end
    if op.op == "create" then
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
    if op.op == "proxy" then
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
    if op.op == "delete" then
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
    if op.op == "update" then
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
        if ok and type(data) == "table" and data.wantInv == true then st.inv_want = true end
        if ok and type(data) == "table" and type(data.invIds) == "table" then
            local ids, parts = {}, {}
            for _, v in ipairs(data.invIds) do
                if type(v) == "number" and not ids[v] then ids[v] = true; parts[#parts + 1] = tostring(v) end
            end
            table.sort(parts)
            local sig = table.concat(parts, ",")
            if sig ~= st.inv_ids_sig then st.inv_ids, st.inv_ids_sig, st.inv_want = ids, sig, true end
        end
        if ok and type(data) == "table" and type(data.invNames) == "table" then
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
        local p = core.game_profiles.get_current()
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
local INV_LOOK_MS, INV_RESEND_MS, INV_MAX_IDS = 60000, 600000, 400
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
            local key = tostring(it.id) .. "\1" .. note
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
local function extra_profile(id)
    for _, a in ipairs(core.login.get_accounts() or {}) do
        if a.id == id then return { id = a.id, name = a.name, running = a.running, extra = true } end
    end
    return nil
end
local function send_hello(stage)
    if FLEET then
        local profs, proxies, settings = nil, nil, {}
        local plist, xlist = core.game_profiles.list(), core.game_profiles.proxies()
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
        if cut and ROLE == "tower" then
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
            profilesCut = cut,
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
        st.rehello_at = now_ms() + 2000
        return
    end
    if o and ok then log("launch ok: profile " .. tostring(o.profile)) end
    if o and not ok then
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
                o.stage, o.req, o.proxy_id = "mkprofile", nil, result.proxy_id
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
                o.stage, o.req, o.proxy_id = "setproxy", nil, result.proxy_id
            else
                finish_op(true)
            end
            return
        end
        if o.stage == "proxy" then
            o.stage, o.req, o.proxy_done = "start", nil, true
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
            return
        end
    end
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
local function park_login_slot()
    if ROLE == "tower" or type(core.get_setting) ~= "function" or type(core.set_setting) ~= "function" then return true end
    local want = PARK_SLOT
    if st.char_count and st.char_count > want then want = st.char_count end
    if want > 50 then want = 50 end
    local ok, cur = pcall(core.get_setting, "autos.auto_login.char_index")
    if ok and cur == want then return true end
    if due("park", 3000) then
        local ok2, res = pcall(core.set_setting, "autos.auto_login.char_index", want)
        local saved = ok2 and res and core.profiles.save and select(2, pcall(core.profiles.save, { keys = { "autos.auto_login.char_index" } }))
        log("Auto Login character slot -> " .. tostring(want) .. " (empty slot: the worker picks the character) " .. tostring(ok2 and res) ..
            ", saved in the profile " .. tostring(saved))
    end
    return false
end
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
            st.create_state = "started"
        else
            if not job_profile_ready(cmd.createProfile or cmd.profile) then return end
            if not park_login_slot() then return end
            if status.enabled then
                local okd = pcall(core.autochar.disable)
                log_once("ac_off", "Auto Char ambient mode was on: switched off (" .. tostring(okd) .. ")", 60000)
                return
            end
            local empty = core.login.get_empty_slot_count()
            if empty ~= nil and empty <= 0 then
                report_error("no_slot", "no empty character slot")
                return
            end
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
-- ===== Human-like typing for the character name (rules from 난수.json) =====
-- 난수.json = 300 synthetic typists built on Dhakal et al. (CHI 2018, 136M keystrokes).
-- Only the per-typist rule numbers are kept here (the 3.3 MB of recorded sessions are not needed):
-- base IKI, hold mean/CV, rollover ratio, corrected-typo prob, IKI CV, thinking-pause prob/median,
-- digraph ratios (left hand, right hand, alternation, repetition).
-- The server may pick the typist per create command: cmd.typist = 0..299, or a table with the same
-- field names as TYPIST_FIELDS (any missing field falls back to the embedded typist).
local TYPE_NAME      = "keys"   -- "keys": type the name key by key with the rules; "paste": old set_text
local TYPE_TYPOS     = true     -- make (and fix with Backspace) typos at the typist's own rate
local TYPE_MAX_TRIES = 2        -- typing that leaves a wrong text this many times in a row -> paste from then on
local TYPIST_FIELDS  = { "base_iki", "hold", "hold_cv", "roll", "typo", "iki_cv", "pause_p", "pause_ms", "left", "right", "alt", "rep" }
local TYPISTS_RAW = [[
165.4,113.6,0.242,0.337,0.032,0.338,0.064,594,1.0553,1.0032,0.9581,1.1189;248.7,117.2,0.174,0.27,0.0353,0.296,0.057,633,1.03,0.9914,0.9884,0.9319;158.1,106.7,0.197,0.498,0.0342,0.398,0.039,1070,1.0579,1.0044,0.9549,1.1386;134.8,93.3,0.207,0.352,0.0413,0.275,0.079,564,1.0671,1.0087,0.9439,1.2066;163.7,107.8,0.174,0.392,0.0338,0.345,0.047,507,1.0559,1.0035,0.9573,1.1234;138.7,114.5,0.221,0.511,0.0486,0.263,0.072,876,1.0655,1.0079,0.9458,1.1946;
289.5,128.4,0.212,0.297,0.0773,0.296,0.07,809,1.0199,0.9868,1.0004,0.8576;232,109.5,0.168,0.326,0.0605,0.385,0.074,1035,1.0345,0.9935,0.983,0.965;228.5,113.6,0.228,0.308,0.0336,0.388,0.067,930,1.0354,0.994,0.9819,0.9721;398.8,108.8,0.181,0.127,0.0535,0.372,0.064,652,0.9976,0.9764,1.0272,0.6922;308.1,109.4,0.159,0.252,0.0515,0.283,0.063,1188,1.0157,0.9848,1.0055,0.8265;410.8,117.3,0.213,0.088,0.0665,0.264,0.065,1088,0.9954,0.9754,1.0298,0.6763;
156.6,97.9,0.19,0.49,0.0517,0.345,0.032,680,1.0585,1.0047,0.9542,1.1427;171.9,114.7,0.246,0.3,0.0598,0.281,0.069,687,1.053,1.0021,0.9608,1.102;211.7,122,0.239,0.348,0.0559,0.252,0.033,1007,1.0402,0.9962,0.9761,1.0078;91.1,102.3,0.194,0.557,0.0429,0.37,0.073,642,1.0729,1.0113,0.937,1.249;301.8,109.1,0.168,0.2,0.0809,0.38,0.022,801,1.0171,0.9855,1.0038,0.8369;303.3,121.3,0.237,0.26,0.051,0.274,0.07,538,1.0168,0.9853,1.0042,0.8344;
181,104.2,0.207,0.407,0.0557,0.266,0.068,1031,1.0499,1.0007,0.9645,1.079;263.2,102.7,0.246,0.214,0.0481,0.327,0.034,820,1.0263,0.9897,0.9928,0.9045;298.7,127.4,0.216,0.207,0.0661,0.291,0.043,963,1.0178,0.9858,1.0029,0.842;290.5,115.4,0.233,0.172,0.0411,0.323,0.074,1110,1.0197,0.9867,1.0007,0.8559;183.7,112.1,0.235,0.456,0.062,0.354,0.021,876,1.049,1.0003,0.9656,1.0724;231.6,138.4,0.163,0.321,0.0639,0.353,0.024,542,1.0346,0.9936,0.9829,0.9658;
157.8,122.3,0.19,0.47,0.0326,0.375,0.078,669,1.058,1.0045,0.9547,1.1394;318.7,120.1,0.247,0.164,0.0664,0.268,0.077,1032,1.0134,0.9838,1.0082,0.8093;787.8,128.3,0.159,0.07,0.1019,0.259,0.05,732,0.9837,0.9699,1.0439,0.5893;234.1,110.1,0.152,0.249,0.0605,0.375,0.024,677,1.0339,0.9933,0.9837,0.9607;197.1,114.3,0.186,0.415,0.047,0.292,0.038,974,1.0447,0.9983,0.9708,1.0406;583.8,119.2,0.166,0.063,0.0934,0.343,0.028,851,0.9837,0.9699,1.0439,0.5893;
120.2,110.8,0.171,0.555,0.0429,0.307,0.072,999,1.0729,1.0113,0.937,1.249;222.6,119.8,0.16,0.231,0.0558,0.34,0.06,1059,1.0371,0.9947,0.9799,0.9844;197,103.1,0.164,0.429,0.0389,0.276,0.056,828,1.0447,0.9983,0.9707,1.0408;194.4,111.2,0.194,0.328,0.0326,0.37,0.043,936,1.0455,0.9987,0.9697,1.0469;231,107.1,0.201,0.275,0.0453,0.393,0.057,1111,1.0347,0.9937,0.9827,0.967;184.8,128.8,0.205,0.47,0.0575,0.288,0.046,1112,1.0486,1.0001,0.966,1.0697;
158.1,106.7,0.21,0.3,0.0428,0.323,0.067,1043,1.0579,1.0044,0.9549,1.1386;189.1,97.4,0.215,0.311,0.0378,0.373,0.032,813,1.0472,0.9994,0.9677,1.0594;239.2,105.6,0.25,0.287,0.053,0.296,0.062,838,1.0325,0.9926,0.9854,0.9505;181,101.8,0.198,0.478,0.0531,0.302,0.055,1138,1.0499,1.0007,0.9645,1.079;298.4,101.1,0.196,0.239,0.0526,0.329,0.031,1088,1.0179,0.9858,1.0029,0.8425;334.7,134.8,0.221,0.161,0.0722,0.375,0.035,1184,1.01,0.9822,1.0123,0.7843;
334.7,127.9,0.2,0.224,0.0735,0.347,0.046,986,1.01,0.9822,1.0123,0.7843;105.5,108.1,0.175,0.582,0.0368,0.342,0.079,917,1.0729,1.0113,0.937,1.249;204.4,109.6,0.167,0.418,0.0698,0.311,0.034,973,1.0424,0.9972,0.9735,1.024;356.2,141,0.174,0.201,0.0759,0.341,0.061,975,1.0057,0.9802,1.0175,0.752;217.3,121.5,0.165,0.341,0.0699,0.365,0.063,917,1.0386,0.9954,0.978,0.9957;408.4,120.2,0.171,0.136,0.0918,0.362,0.061,859,0.9958,0.9756,1.0293,0.6794;
118.3,110.4,0.159,0.622,0.0191,0.292,0.036,763,1.0729,1.0113,0.937,1.249;130.6,107.9,0.236,0.48,0.0225,0.276,0.031,864,1.0689,1.0095,0.9417,1.2198;129.8,108.2,0.18,0.492,0.0337,0.272,0.024,1068,1.0693,1.0097,0.9413,1.2224;516.1,125.5,0.178,0.095,0.1118,0.341,0.056,807,0.9837,0.9699,1.0439,0.5893;190.7,99.3,0.237,0.307,0.0452,0.34,0.044,1002,1.0467,0.9992,0.9683,1.0556;168.3,108,0.215,0.468,0.0587,0.313,0.07,737,1.0542,1.0027,0.9593,1.1113;
287.6,124.3,0.247,0.302,0.0858,0.339,0.04,870,1.0204,0.987,0.9999,0.8609;220.2,115.4,0.153,0.323,0.0715,0.274,0.021,894,1.0378,0.9951,0.979,0.9895;251,125,0.22,0.307,0.0446,0.311,0.039,788,1.0294,0.9912,0.9891,0.9274;153.7,100,0.242,0.473,0.0404,0.295,0.045,792,1.0596,1.0052,0.9529,1.1508;204.7,112,0.207,0.389,0.0655,0.386,0.042,735,1.0423,0.9972,0.9736,1.0233;221.7,130.3,0.217,0.222,0.0613,0.257,0.024,717,1.0373,0.9949,0.9796,0.9863;
285.1,113.4,0.176,0.19,0.0544,0.34,0.029,874,1.021,0.9873,0.9992,0.8652;139.8,125.2,0.152,0.59,0.0442,0.345,0.056,1124,1.0651,1.0077,0.9463,1.1913;180.3,101.1,0.187,0.383,0.0392,0.298,0.076,1010,1.0501,1.0008,0.9643,1.0808;299.8,133.1,0.231,0.255,0.0611,0.377,0.025,695,1.0176,0.9857,1.0032,0.8402;194.1,127.4,0.184,0.392,0.0496,0.285,0.034,1131,1.0456,0.9987,0.9696,1.0476;302.1,113.1,0.218,0.155,0.043,0.368,0.035,1081,1.0171,0.9855,1.0039,0.8364;
313.7,129,0.163,0.23,0.0823,0.278,0.041,1146,1.0145,0.9843,1.0069,0.8173;255,117.6,0.155,0.324,0.0608,0.306,0.043,923,1.0283,0.9907,0.9903,0.9198;322.4,115.4,0.222,0.199,0.0657,0.345,0.042,774,1.0126,0.9834,1.0092,0.8034;135.5,111.1,0.236,0.422,0.0218,0.303,0.07,1017,1.0668,1.0086,0.9442,1.2044;101.5,113.2,0.16,0.587,0.0251,0.384,0.038,1121,1.0729,1.0113,0.937,1.249;144.6,108.5,0.244,0.541,0.032,0.397,0.058,751,1.0631,1.0068,0.9487,1.177;
370.5,133.6,0.189,0.152,0.0715,0.355,0.042,993,1.0029,0.9789,1.0209,0.7314;231.3,108.9,0.171,0.363,0.0435,0.294,0.079,996,1.0346,0.9936,0.9828,0.9664;118.4,105.7,0.197,0.592,0.0318,0.252,0.021,985,1.0729,1.0113,0.937,1.249;203.6,111.1,0.193,0.397,0.0468,0.264,0.029,973,1.0427,0.9973,0.9732,1.0258;204.5,124.6,0.225,0.431,0.0496,0.279,0.067,1188,1.0424,0.9972,0.9735,1.0237;173.4,116.8,0.169,0.409,0.0506,0.352,0.069,546,1.0525,1.0019,0.9614,1.0981;
236.3,105.7,0.235,0.28,0.0715,0.373,0.025,974,1.0333,0.993,0.9844,0.9563;136.3,99.1,0.162,0.405,0.0467,0.314,0.072,631,1.0665,1.0084,0.9446,1.202;110.8,104.4,0.184,0.584,0.0412,0.286,0.03,569,1.0729,1.0113,0.937,1.249;430,126.9,0.153,0.138,0.0807,0.369,0.021,1133,0.9921,0.9738,1.0338,0.6514;144.6,100.2,0.234,0.383,0.036,0.297,0.048,924,1.0631,1.0068,0.9487,1.177;132,107.9,0.203,0.389,0.0339,0.332,0.066,785,1.0683,1.0092,0.9424,1.2154;
260.1,113.7,0.152,0.215,0.0709,0.375,0.072,508,1.0271,0.9901,0.9919,0.9102;236.1,119.7,0.197,0.259,0.039,0.307,0.063,902,1.0333,0.993,0.9844,0.9567;270.5,139.7,0.246,0.282,0.0645,0.274,0.047,1115,1.0245,0.9889,0.995,0.8911;233.9,106.5,0.21,0.317,0.0482,0.375,0.037,531,1.0339,0.9933,0.9836,0.9611;108.6,101.5,0.197,0.392,0.0377,0.366,0.069,853,1.0729,1.0113,0.937,1.249;275.8,119.4,0.154,0.185,0.0566,0.253,0.037,878,1.0232,0.9883,0.9965,0.8816;
165.6,105.5,0.178,0.372,0.0573,0.387,0.026,682,1.0552,1.0032,0.9582,1.1184;202.7,130.6,0.163,0.352,0.0462,0.367,0.052,901,1.0429,0.9975,0.9728,1.0278;447.6,125.3,0.21,0.076,0.0813,0.284,0.038,983,0.9891,0.9725,1.0374,0.6294;193.1,109.6,0.206,0.285,0.0536,0.396,0.02,1193,1.0459,0.9989,0.9693,1.0499;266.4,113,0.153,0.258,0.0449,0.391,0.042,1179,1.0255,0.9894,0.9938,0.8986;201.3,115,0.234,0.34,0.0303,0.278,0.035,1131,1.0434,0.9977,0.9723,1.031;
107.9,87.2,0.238,0.402,0.0311,0.287,0.041,784,1.0729,1.0113,0.937,1.249;191.8,108.5,0.176,0.383,0.0666,0.362,0.047,769,1.0463,0.999,0.9688,1.053;177.1,114.1,0.168,0.434,0.0373,0.287,0.031,625,1.0512,1.0013,0.963,1.0888;449,139.5,0.205,0.08,0.0704,0.304,0.079,735,0.9888,0.9724,1.0377,0.6277;197,114.6,0.24,0.423,0.0363,0.367,0.041,657,1.0447,0.9983,0.9707,1.0408;122.2,103.6,0.243,0.629,0.0298,0.259,0.022,1013,1.0726,1.0112,0.9373,1.2473;
303.7,114.2,0.157,0.248,0.0579,0.251,0.041,1032,1.0167,0.9853,1.0043,0.8337;184.3,124,0.189,0.28,0.0418,0.302,0.071,1016,1.0488,1.0002,0.9658,1.0709;188.4,125.2,0.22,0.37,0.0384,0.348,0.036,889,1.0474,0.9996,0.9675,1.0611;152.1,105.4,0.246,0.406,0.0269,0.323,0.052,797,1.0602,1.0055,0.9522,1.1553;242,114.9,0.21,0.338,0.0621,0.313,0.071,713,1.0317,0.9923,0.9863,0.9449;150.6,124.9,0.216,0.479,0.0413,0.378,0.029,883,1.0608,1.0057,0.9515,1.1596;
159.1,123.9,0.249,0.42,0.0427,0.388,0.068,923,1.0576,1.0042,0.9553,1.1359;238.8,100.6,0.166,0.353,0.0644,0.251,0.05,762,1.0326,0.9927,0.9852,0.9513;301.8,111.3,0.16,0.206,0.084,0.398,0.06,691,1.0171,0.9855,1.0038,0.8369;152.5,101,0.241,0.55,0.0421,0.297,0.078,1186,1.06,1.0054,0.9524,1.1542;132.5,102,0.236,0.598,0.0299,0.315,0.04,704,1.0681,1.0091,0.9427,1.2138;125.9,96.2,0.25,0.433,0.0328,0.297,0.059,911,1.071,1.0105,0.9393,1.235;
426.3,130.1,0.152,0.127,0.0833,0.391,0.024,1002,0.9927,0.9741,1.0331,0.6561;287.7,110.8,0.224,0.244,0.0696,0.275,0.058,1046,1.0204,0.987,0.9999,0.8607;290.2,117.3,0.238,0.288,0.0763,0.352,0.025,1188,1.0198,0.9867,1.0006,0.8564;272,112.7,0.191,0.264,0.0834,0.285,0.068,822,1.0241,0.9887,0.9954,0.8884;253.8,131.4,0.207,0.312,0.0631,0.276,0.025,510,1.0287,0.9908,0.99,0.9221;182.9,106.3,0.209,0.356,0.0299,0.344,0.042,854,1.0492,1.0004,0.9653,1.0744;
180.9,110.2,0.245,0.437,0.0461,0.256,0.071,873,1.0499,1.0007,0.9645,1.0793;208.9,112.8,0.219,0.425,0.0682,0.258,0.074,878,1.0411,0.9966,0.9751,1.0139;186.1,104.5,0.229,0.396,0.0329,0.348,0.038,914,1.0482,0.9999,0.9666,1.0666;191.4,106.7,0.207,0.293,0.0553,0.349,0.072,678,1.0465,0.9991,0.9686,1.0539;295,123.9,0.153,0.263,0.0774,0.327,0.04,687,1.0187,0.9862,1.0019,0.8483;259.3,108.3,0.209,0.299,0.0793,0.357,0.062,1047,1.0273,0.9902,0.9917,0.9117;
660.9,137.4,0.167,0.061,0.0592,0.336,0.044,743,0.9837,0.9699,1.0439,0.5893;169.7,100.7,0.197,0.385,0.0433,0.364,0.054,799,1.0537,1.0025,0.9599,1.1076;151.1,99.3,0.179,0.5,0.0349,0.343,0.03,815,1.0606,1.0056,0.9517,1.1582;149.9,94.7,0.199,0.51,0.0493,0.274,0.026,1026,1.061,1.0059,0.9512,1.1616;107.9,98,0.217,0.647,0.0263,0.261,0.067,1139,1.0729,1.0113,0.937,1.249;185,112.4,0.172,0.441,0.0635,0.302,0.076,852,1.0486,1.0001,0.9661,1.0692;
189.2,111.3,0.247,0.313,0.0373,0.258,0.043,1155,1.0472,0.9994,0.9678,1.0591;202.2,114.3,0.202,0.27,0.0338,0.254,0.029,564,1.0431,0.9975,0.9727,1.0289;168.5,110.5,0.218,0.401,0.0593,0.32,0.058,1046,1.0542,1.0027,0.9594,1.1108;100.6,105.4,0.154,0.483,0.0335,0.369,0.055,507,1.0729,1.0113,0.937,1.249;132.4,99.1,0.205,0.417,0.0308,0.332,0.055,901,1.0681,1.0092,0.9426,1.2141;192.6,122.1,0.205,0.339,0.0422,0.318,0.061,1142,1.0461,0.9989,0.9691,1.0511;
295.5,120.6,0.238,0.282,0.041,0.361,0.038,975,1.0186,0.9861,1.0021,0.8474;173.4,115.6,0.193,0.299,0.0371,0.255,0.04,1083,1.0525,1.0019,0.9614,1.0981;219.9,103,0.176,0.381,0.0332,0.308,0.036,836,1.0379,0.9951,0.9789,0.9901;240.2,97.2,0.227,0.355,0.0656,0.328,0.032,781,1.0322,0.9925,0.9857,0.9485;130.3,115.7,0.212,0.528,0.0266,0.343,0.038,1081,1.069,1.0096,0.9416,1.2208;251.1,109.9,0.159,0.322,0.0666,0.296,0.055,1039,1.0294,0.9912,0.9891,0.9272;
182.7,120.1,0.164,0.307,0.0481,0.286,0.037,656,1.0493,1.0004,0.9652,1.0749;199.7,111.9,0.155,0.44,0.0605,0.352,0.067,1059,1.0439,0.9979,0.9717,1.0346;145.2,108.9,0.241,0.404,0.0337,0.281,0.056,628,1.0629,1.0067,0.949,1.1752;588.9,140.4,0.164,0.064,0.0513,0.369,0.045,1102,0.9837,0.9699,1.0439,0.5893;141,99,0.2,0.466,0.027,0.387,0.024,946,1.0646,1.0075,0.9469,1.1877;174.3,99.9,0.189,0.367,0.0299,0.331,0.07,1017,1.0521,1.0017,0.9618,1.0958;
107.8,105.6,0.224,0.606,0.0302,0.301,0.07,665,1.0729,1.0113,0.937,1.249;137.7,107.2,0.174,0.401,0.0441,0.264,0.04,636,1.0659,1.0081,0.9453,1.1977;183.4,121.1,0.157,0.295,0.033,0.265,0.062,628,1.0491,1.0003,0.9655,1.0731;440.7,126.8,0.242,0.078,0.0995,0.315,0.075,645,0.9902,0.973,1.036,0.638;267.5,120,0.166,0.235,0.0677,0.378,0.048,835,1.0252,0.9892,0.9941,0.8966;264.8,109.2,0.154,0.182,0.0613,0.373,0.068,509,1.0259,0.9895,0.9933,0.9015;
157,106.9,0.223,0.459,0.0248,0.342,0.041,1181,1.0583,1.0046,0.9544,1.1416;418.1,130.4,0.247,0.128,0.0963,0.263,0.03,960,0.9941,0.9748,1.0314,0.6667;415.2,131.3,0.226,0.126,0.0606,0.284,0.067,677,0.9946,0.975,1.0307,0.6705;106.8,93.6,0.176,0.483,0.0271,0.372,0.039,825,1.0729,1.0113,0.937,1.249;180,106.3,0.161,0.366,0.0468,0.252,0.071,844,1.0502,1.0008,0.9641,1.0815;168.9,116.9,0.241,0.285,0.0459,0.368,0.058,958,1.054,1.0026,0.9596,1.1097;
301.5,116.1,0.226,0.199,0.0568,0.294,0.067,914,1.0172,0.9855,1.0037,0.8373;160.4,110.6,0.244,0.429,0.0295,0.387,0.028,674,1.0571,1.004,0.9559,1.1323;156,117.9,0.228,0.325,0.0274,0.375,0.026,1152,1.0587,1.0048,0.9539,1.1444;168.6,101.8,0.166,0.411,0.0562,0.342,0.038,1049,1.0541,1.0027,0.9594,1.1105;326.3,134.6,0.157,0.144,0.0755,0.342,0.073,1178,1.0118,0.983,1.0102,0.7973;170.1,103.6,0.234,0.483,0.0532,0.277,0.033,706,1.0536,1.0024,0.9601,1.1066;
110.2,109.4,0.173,0.466,0.0186,0.352,0.06,1199,1.0729,1.0113,0.937,1.249;205.3,113.1,0.177,0.351,0.0345,0.398,0.071,1127,1.0422,0.9971,0.9738,1.0219;264.2,121.5,0.157,0.182,0.0546,0.354,0.06,1164,1.026,0.9896,0.9931,0.9026;540,124.4,0.169,0.066,0.0638,0.39,0.055,780,0.9837,0.9699,1.0439,0.5893;149.4,106.3,0.169,0.449,0.0437,0.351,0.058,717,1.0612,1.006,0.9509,1.163;208.5,113.3,0.24,0.383,0.0392,0.326,0.073,576,1.0412,0.9967,0.9749,1.0148;
487.8,130.4,0.216,0.091,0.0941,0.297,0.03,852,0.9837,0.9699,1.0439,0.5893;564.6,131.9,0.153,0.096,0.1086,0.336,0.05,668,0.9837,0.9699,1.0439,0.5893;336,115.7,0.161,0.15,0.064,0.323,0.048,617,1.0097,0.9821,1.0126,0.7823;268.9,112.4,0.226,0.238,0.0381,0.36,0.078,505,1.0249,0.9891,0.9945,0.894;152.5,97.6,0.246,0.327,0.0481,0.269,0.078,534,1.06,1.0054,0.9524,1.1542;119.6,113.5,0.153,0.414,0.0423,0.256,0.067,571,1.0729,1.0113,0.937,1.249;
419.4,137.2,0.182,0.152,0.0891,0.318,0.041,1141,0.9939,0.9747,1.0316,0.665;148.3,109,0.235,0.541,0.0337,0.346,0.078,814,1.0617,1.0062,0.9504,1.1662;164.9,108.8,0.242,0.483,0.0386,0.314,0.026,847,1.0554,1.0033,0.9579,1.1203;214.5,136.8,0.244,0.261,0.0613,0.301,0.039,785,1.0394,0.9958,0.9771,1.0017;395,124.1,0.217,0.132,0.0635,0.343,0.031,808,0.9983,0.9767,1.0264,0.6973;158.3,104.5,0.247,0.388,0.0388,0.284,0.023,965,1.0579,1.0044,0.955,1.1381;
313.6,110.8,0.236,0.203,0.048,0.384,0.074,1048,1.0145,0.9843,1.0069,0.8175;199.6,107.8,0.187,0.296,0.0675,0.329,0.036,1161,1.0439,0.9979,0.9717,1.0348;337.2,132.4,0.198,0.216,0.043,0.26,0.069,1004,1.0095,0.9819,1.0129,0.7804;327.3,122.3,0.218,0.224,0.0447,0.374,0.023,893,1.0116,0.9829,1.0104,0.7957;153.5,104.1,0.154,0.42,0.032,0.266,0.076,921,1.0597,1.0052,0.9528,1.1514;147.9,106.7,0.156,0.515,0.0402,0.328,0.046,1106,1.0618,1.0062,0.9502,1.1673;
309.5,117.5,0.211,0.226,0.0607,0.304,0.05,746,1.0154,0.9847,1.0058,0.8242;251.4,112.1,0.206,0.253,0.0498,0.362,0.028,736,1.0293,0.9911,0.9892,0.9267;214.7,105,0.247,0.234,0.0614,0.368,0.053,830,1.0394,0.9958,0.9771,1.0013;218.7,109.4,0.158,0.259,0.0575,0.361,0.039,529,1.0382,0.9953,0.9785,0.9927;286.4,114.3,0.207,0.281,0.0873,0.388,0.072,617,1.0207,0.9871,0.9995,0.863;137.8,97.8,0.217,0.446,0.045,0.326,0.038,1158,1.0659,1.0081,0.9454,1.1974;
228.2,114.3,0.158,0.214,0.0669,0.385,0.024,910,1.0355,0.994,0.9818,0.9727;446.8,116.1,0.191,0.11,0.1055,0.303,0.045,1045,0.9892,0.9725,1.0372,0.6304;172,114.8,0.171,0.4,0.0318,0.262,0.049,807,1.0529,1.0021,0.9609,1.1017;282.3,120.8,0.172,0.287,0.0754,0.373,0.034,530,1.0216,0.9876,0.9984,0.8701;202.8,106.2,0.233,0.354,0.0627,0.35,0.069,1036,1.0429,0.9975,0.9729,1.0276;499.5,125.5,0.167,0.084,0.0798,0.392,0.061,1025,0.9837,0.9699,1.0439,0.5893;
189.1,107.3,0.212,0.256,0.035,0.361,0.025,1121,1.0472,0.9994,0.9677,1.0594;260,125.8,0.222,0.228,0.048,0.34,0.02,896,1.0271,0.9901,0.9919,0.9104;111.3,99.4,0.215,0.575,0.043,0.327,0.04,895,1.0729,1.0113,0.937,1.249;163.5,105,0.236,0.313,0.0512,0.334,0.069,1126,1.056,1.0035,0.9573,1.124;130.9,101.2,0.208,0.45,0.0302,0.336,0.065,1079,1.0688,1.0095,0.9419,1.2189;259.9,111.3,0.189,0.206,0.0547,0.327,0.036,756,1.0271,0.9901,0.9918,0.9106;
346.8,117.5,0.178,0.21,0.0887,0.321,0.058,699,1.0075,0.981,1.0153,0.7659;280.4,129.7,0.231,0.295,0.0454,0.396,0.072,882,1.0221,0.9878,0.9979,0.8735;239.2,115.7,0.187,0.225,0.0409,0.304,0.041,793,1.0325,0.9926,0.9854,0.9505;163.1,124,0.202,0.451,0.0363,0.365,0.02,551,1.0561,1.0036,0.9571,1.1251;407.7,120.2,0.178,0.142,0.0472,0.308,0.067,570,0.996,0.9757,1.0291,0.6803;138.3,110.5,0.183,0.408,0.0256,0.255,0.04,887,1.0657,1.008,0.9456,1.1958;
131.7,116.6,0.228,0.344,0.0321,0.322,0.075,808,1.0684,1.0093,0.9423,1.2163;300.7,122.6,0.167,0.259,0.0876,0.359,0.025,684,1.0174,0.9856,1.0035,0.8387;154.7,129.5,0.189,0.533,0.0362,0.356,0.047,691,1.0592,1.005,0.9534,1.148;170.9,95.7,0.158,0.357,0.0578,0.272,0.031,657,1.0533,1.0023,0.9604,1.1045;196.4,118.4,0.161,0.329,0.0608,0.343,0.077,662,1.0449,0.9984,0.9705,1.0422;290.9,125.3,0.158,0.246,0.077,0.268,0.022,1187,1.0196,0.9866,1.0008,0.8552;
292.2,119.5,0.184,0.27,0.0424,0.344,0.067,1148,1.0193,0.9865,1.0012,0.853;250.3,118,0.17,0.321,0.0513,0.279,0.021,744,1.0296,0.9913,0.9889,0.9288;177.4,105.3,0.186,0.315,0.0601,0.283,0.079,733,1.0511,1.0012,0.9631,1.088;249.8,132.3,0.234,0.197,0.0565,0.344,0.079,697,1.0297,0.9913,0.9887,0.9297;221.3,114.1,0.208,0.315,0.0514,0.335,0.044,1123,1.0375,0.9949,0.9794,0.9872;259.7,117.9,0.195,0.326,0.0678,0.317,0.028,731,1.0272,0.9901,0.9918,0.911;
212.5,113.5,0.206,0.312,0.0581,0.252,0.044,501,1.04,0.9961,0.9764,1.006;236.7,116,0.206,0.299,0.0571,0.342,0.024,1114,1.0332,0.9929,0.9846,0.9555;187,114.2,0.198,0.284,0.0604,0.368,0.041,926,1.0479,0.9998,0.9669,1.0644;165.6,105.3,0.248,0.405,0.03,0.399,0.044,578,1.0552,1.0032,0.9582,1.1184;135.6,93.1,0.239,0.351,0.0284,0.27,0.071,771,1.0668,1.0085,0.9443,1.2041;152.7,115.5,0.212,0.508,0.0248,0.279,0.068,1049,1.06,1.0054,0.9524,1.1536;
177,114,0.21,0.395,0.033,0.344,0.065,1059,1.0512,1.0013,0.9629,1.089;157.4,123,0.207,0.319,0.049,0.346,0.068,838,1.0582,1.0045,0.9546,1.1405;504.2,131.4,0.218,0.063,0.1079,0.368,0.053,988,0.9837,0.9699,1.0439,0.5893;301.6,119.2,0.17,0.279,0.0894,0.382,0.031,1046,1.0172,0.9855,1.0037,0.8372;125.2,99.2,0.194,0.531,0.0248,0.368,0.043,567,1.0713,1.0106,0.9389,1.2373;264.7,134.2,0.244,0.286,0.0639,0.372,0.032,504,1.0259,0.9896,0.9933,0.9017;
265.1,106.5,0.167,0.297,0.059,0.257,0.061,718,1.0258,0.9895,0.9934,0.901;229.6,110,0.164,0.361,0.0534,0.335,0.02,603,1.0351,0.9938,0.9822,0.9699;394.1,113.5,0.188,0.172,0.0597,0.304,0.065,1076,0.9984,0.9768,1.0262,0.6986;264.5,121.8,0.199,0.299,0.0745,0.394,0.068,651,1.0259,0.9896,0.9932,0.9021;224,119.1,0.241,0.393,0.0589,0.351,0.042,1089,1.0367,0.9946,0.9803,0.9815;125.5,101.5,0.245,0.418,0.041,0.269,0.046,1017,1.0711,1.0106,0.939,1.2364;
380.1,120.4,0.209,0.178,0.0469,0.377,0.062,628,1.001,0.978,1.0231,0.7178;196.3,114.7,0.242,0.377,0.042,0.286,0.072,534,1.0449,0.9984,0.9705,1.0424;445.2,148.3,0.226,0.082,0.0727,0.257,0.049,1164,0.9895,0.9726,1.0369,0.6324;128.2,110.2,0.207,0.506,0.0382,0.343,0.055,725,1.07,1.01,0.9405,1.2275;124.2,100.5,0.235,0.506,0.0316,0.252,0.064,631,1.0717,1.0108,0.9383,1.2406;172.3,98.1,0.237,0.361,0.052,0.307,0.023,834,1.0528,1.0021,0.961,1.1009;
175.1,109.4,0.156,0.329,0.0375,0.377,0.079,775,1.0519,1.0016,0.9621,1.0938;138.8,100.8,0.202,0.343,0.049,0.254,0.042,646,1.0655,1.0079,0.9459,1.1943;260.8,124.1,0.176,0.301,0.0379,0.262,0.054,1009,1.0269,0.99,0.9921,0.9089;398.7,117.4,0.174,0.147,0.0741,0.395,0.026,602,0.9976,0.9764,1.0272,0.6923;468.4,150.4,0.16,0.075,0.1083,0.398,0.05,785,0.9857,0.9709,1.0415,0.6042;150.5,108.6,0.188,0.456,0.0387,0.331,0.049,515,1.0608,1.0058,0.9514,1.1599;
204.6,120.7,0.208,0.365,0.0328,0.331,0.077,749,1.0424,0.9972,0.9735,1.0235;344.3,109.9,0.241,0.202,0.0764,0.356,0.07,1068,1.008,0.9813,1.0147,0.7697;314.5,121.9,0.166,0.146,0.041,0.366,0.023,771,1.0143,0.9842,1.0072,0.8161;144.1,102.9,0.171,0.451,0.0253,0.374,0.025,973,1.0633,1.0069,0.9484,1.1784;165.5,95.8,0.212,0.325,0.0298,0.263,0.034,549,1.0552,1.0032,0.9581,1.1187;508.5,135.6,0.169,0.071,0.0837,0.367,0.058,722,0.9837,0.9699,1.0439,0.5893;
131.1,102.9,0.188,0.407,0.04,0.399,0.044,527,1.0687,1.0094,0.942,1.2182;264.9,115.1,0.191,0.205,0.0566,0.259,0.044,861,1.0258,0.9895,0.9933,0.9013;148.2,99.8,0.229,0.333,0.0301,0.295,0.044,972,1.0617,1.0062,0.9504,1.1665;768.8,145.6,0.226,0.064,0.1111,0.277,0.061,1144,0.9837,0.9699,1.0439,0.5893;124.7,106.5,0.228,0.419,0.0248,0.313,0.075,1161,1.0715,1.0107,0.9386,1.239;199.2,104.1,0.207,0.339,0.0619,0.266,0.032,1035,1.044,0.998,0.9715,1.0358;
104.8,107.4,0.186,0.36,0.0276,0.286,0.06,751,1.0729,1.0113,0.937,1.249;159.8,103.4,0.203,0.413,0.0455,0.291,0.049,767,1.0573,1.0041,0.9556,1.134;195.4,108.8,0.235,0.357,0.0385,0.317,0.072,657,1.0452,0.9985,0.9701,1.0445;555.7,119.2,0.203,0.091,0.0819,0.251,0.058,1043,0.9837,0.9699,1.0439,0.5893;170.6,118.9,0.157,0.294,0.0437,0.308,0.054,1062,1.0534,1.0023,0.9603,1.1053;397.3,112.3,0.196,0.108,0.0643,0.273,0.07,663,0.9978,0.9765,1.0269,0.6942;
157.3,106.7,0.216,0.373,0.0448,0.313,0.047,1192,1.0582,1.0046,0.9545,1.1408;302,116.7,0.213,0.273,0.0816,0.294,0.071,504,1.0171,0.9855,1.0038,0.8365;149,122.3,0.249,0.53,0.0238,0.397,0.039,927,1.0614,1.006,0.9507,1.1642;141.1,97,0.23,0.589,0.0458,0.296,0.077,515,1.0645,1.0075,0.947,1.1874;115.5,94.4,0.173,0.39,0.0383,0.326,0.075,692,1.0729,1.0113,0.937,1.249;196.1,98,0.207,0.443,0.0603,0.321,0.05,536,1.045,0.9984,0.9704,1.0429;
185.2,104,0.199,0.323,0.0292,0.367,0.052,693,1.0485,1,0.9662,1.0688;127.3,100.2,0.225,0.554,0.021,0.323,0.053,577,1.0703,1.0102,0.94,1.2305;187.2,104,0.244,0.396,0.0576,0.258,0.047,696,1.0478,0.9997,0.967,1.0639;228.1,116.7,0.238,0.39,0.0437,0.287,0.048,680,1.0355,0.994,0.9817,0.973;270.3,122.5,0.242,0.314,0.0705,0.267,0.04,515,1.0245,0.9889,0.9949,0.8915;181,114.6,0.181,0.288,0.0606,0.261,0.068,676,1.0499,1.0007,0.9645,1.079;
267.9,120.6,0.164,0.22,0.0456,0.389,0.057,1108,1.0251,0.9892,0.9942,0.8958;167.7,95.7,0.165,0.457,0.0599,0.385,0.062,970,1.0544,1.0028,0.9591,1.1129;152.8,108.5,0.22,0.476,0.0294,0.334,0.062,749,1.0599,1.0053,0.9525,1.1533;263.3,123.8,0.214,0.286,0.0664,0.307,0.025,979,1.0262,0.9897,0.9929,0.9043;137.3,113.5,0.165,0.477,0.0244,0.366,0.031,682,1.0661,1.0082,0.9451,1.1989;167.2,94.8,0.168,0.329,0.0333,0.373,0.03,1060,1.0546,1.0029,0.9588,1.1142;
187,116.9,0.176,0.418,0.0283,0.387,0.056,577,1.0479,0.9998,0.9669,1.0644;207.6,110,0.228,0.377,0.0481,0.394,0.057,573,1.0415,0.9968,0.9746,1.0168;277.2,118.8,0.176,0.199,0.0749,0.332,0.068,764,1.0228,0.9881,0.9969,0.8791;245.3,112,0.231,0.214,0.0636,0.289,0.078,839,1.0309,0.9919,0.9873,0.9385;176.6,107.1,0.189,0.437,0.0315,0.253,0.028,1198,1.0514,1.0014,0.9628,1.09;228,117.8,0.25,0.373,0.0733,0.32,0.033,1134,1.0356,0.994,0.9817,0.9732
]]
local typists_cache = nil
local function typists()
    if typists_cache then return typists_cache end
    typists_cache = {}
    for row in string.gmatch(TYPISTS_RAW, "[^;]+") do
        local p, i = {}, 0
        for v in string.gmatch(row, "[^,%s]+") do i = i + 1; p[TYPIST_FIELDS[i]] = tonumber(v) end
        if i == #TYPIST_FIELDS then typists_cache[#typists_cache + 1] = p end
    end
    return typists_cache
end
local function str_hash(s)
    local h = 5381
    s = tostring(s or "")
    for i = 1, #s do h = (h * 33 + string.byte(s, i)) % 2147483647 end
    return h
end
-- the same account always types like the same person, unless the server says otherwise
local function pick_typist(cmd)
    local list = typists()
    local want = cmd and cmd.typist
    local base
    if type(want) == "number" and list[math.floor(want) + 1] then
        base = list[math.floor(want) + 1]
    else
        local key = (st.account and st.account.id) or (cmd and cmd.profile) or "?"
        base = list[str_hash(key) % #list + 1]
    end
    local p = {}
    for k, v in pairs(base) do p[k] = v end
    if type(want) == "table" then
        for _, k in ipairs(TYPIST_FIELDS) do if type(want[k]) == "number" then p[k] = want[k] end end
    end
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
local function typing_release(ty)
    if not ty or not ty.held then return end
    for ch in pairs(ty.held) do key_msg(ch, false) end
    ty.held = {}
end
-- start typing `text` into the edit control `box`; returns the typing state or nil (then paste)
local function typing_start(cmd, box, text, t)
    if TYPE_NAME ~= "keys" or st.type_broken or not typable(text) then return nil end
    if not (core.input and core.input.call_wndproc) then return nil end
    local p = pick_typist(cmd)
    local ev, keys = plan_timeline(text, p)
    pcall(function() return box:set_text("") end)
    pcall(function() return box:click() end)
    pcall(function() return box:set_focus() end)
    local typos = 0
    for _, k in ipairs(keys) do if k.typo then typos = typos + 1 end end
    log(string.format("create: typing %s (%d keys, %d typo%s, ~%d ms, IKI %.0f ms, hold %.0f ms)",
        text, #keys, typos, typos == 1 and "" or "s", math.floor(ev[#ev].at), p.base_iki, p.hold))
    return { text = text, ev = ev, i = 1, t0 = t, held = {} }
end
-- send what is due; returns true when every event has been sent
local function typing_step(ty, t)
    local el = t - ty.t0
    while ty.ev[ty.i] and ty.ev[ty.i].at <= el do
        local e = ty.ev[ty.i]
        key_msg(e.ch, e.down)
        ty.held[e.ch] = e.down or nil
        ty.i = ty.i + 1
    end
    return ty.ev[ty.i] == nil
end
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
local function find_page(ids)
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
local function find_box()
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
local function key_step()
    if not (st.cc and st.cc.keyup) then return false end
    if type(st.cc.keyup) == "number" and now_ms() < st.cc.keyup then return true end
    pcall(core.input.call_wndproc, 0x0101, 0x0D, 0xC01C0001)
    st.cc.keyup = nil
    return true
end
local function send_enter(box, k)
    local way = (k - 1) % 3 + 1
    if way == 3 then
        local ok, r, e = pcall(function() return box:press_key(0x0D) end)
        log("create: Enter, box key -> " .. tostring(ok and r) .. ((ok and e) and (" " .. tostring(e)) or (not ok and (" " .. tostring(r)) or "")))
    elseif way == 1 and core.input and core.input.call_wndproc then
        pcall(core.input.call_wndproc, 0x0100, 0x0D, 0x001C0001)
        pcall(core.input.call_wndproc, 0x0102, 0x0D, 0x001C0001)
        local p = pick_typist(st.cmd)
        st.cc.keyup = now_ms() + math.max(30, lognorm(p.hold * 0.85, p.hold_cv))
        log("create: Enter, window message")
    else
        local ok, e = pcall(core.input.press_key, 0x0D)
        log("create: Enter, key press -> " .. tostring(ok) .. (ok and "" or (" " .. tostring(e))))
    end
end
local function press_box_ok(box, bh)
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
local function slot_xy(index)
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
local function window_at(x, y)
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
    if st.cc then typing_release(st.cc.ty) end
    st.cc = nil
end
local function submit_name(cc, have, want, t)
    local okg, got = pcall(function() return have[5000]:get_text() end)
    cc.name = (okg and type(got) == "string" and got ~= "") and got or want
    click(have[2001])
    cc.phase, cc.t, cc.asked, cc.oks, cc.enters, cc.coded, cc.again = "verdict", t, false, 0, 0, nil, nil
    cc.ty, cc.ok_at = nil, nil
    log("create: name " .. tostring(cc.name) .. " -> OK")
end
local function click_create(cmd, step, n)
    local t = now_ms()
    local cc = st.cc
    if cc and cc.phase == "done" then
        if due("created_report", 3000) then report({ event = "char_created", charName = cc.name, class = cmd.class }) end
        return
    end
    if cc and key_step() then return end
    if cc and t - cc.t < CLICK_GAP_MS then return end
    if not cc then
        if type(n) ~= "number" then return end
        if not park_login_slot() then return end
        local acs = core.autochar and core.autochar.get_status and core.autochar.get_status()
        if acs and (acs.request == "pending" or acs.request == "finishing") then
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
        st.create_state = "started"
        log("creating character by clicks (job " .. tostring(cmd.class) .. ")")
        return
    end
    if t - cc.start > 180000 then
        cc_reset("gave up after 3 minutes, starting again")
        report_error("create_failed", "character creation by clicks took too long (phase " .. tostring(cc.phase) .. ")")
        return
    end
    local plan = STAT_PLAN[cmd.class or ""] or { 0, 1 }
    if cc.phase == "select" then
        if type(n) ~= "number" then return end
        local _, have = find_page({ 2001, 2002, 2003 })
        if not have then return end
        if click(have[2002]) then cc.phase, cc.t = "form", t end
        return
    end
    local page, have = find_page({ 5000, 2000, 4000, 4001, 4006, 4007 })
    if cc.phase == "form" then
        if not page then
            if t - cc.t > 15000 then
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
        cc.made_seen = true
        local cs = st.pk.create_sent
        if cs and cs.st then
            log(string.format("create: the server made %s, STR %d DEX %d INT %d LUK %d", tostring(cs.name), cs.st[1], cs.st[2], cs.st[3], cs.st[4]))
        end
    end
    if not page then
        if cc.ty then typing_release(cc.ty) end
        if cc.phase == "wait_done" and type(n) == "number" then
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
    if cc.phase == "down" then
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
    if cc.phase == "up" then
        local id = table.remove(cc.up, 1)
        if id then
            if have[id] and enabled(have[id]) then click(have[id]) end
            cc.t = t
            return
        end
        cc.phase, cc.t = "check_stats", t
        return
    end
    if cc.phase == "check_stats" then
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
        if last and t - last.t < NAME_GAP_MS then return end
        cc.refused = cc.refused or {}
        local srv = type(cmd.newName) == "string" and cmd.newName ~= "" and cmd.newName or nil
        if srv and cc.refused[string.lower(srv)] and t - (cc.refused_t or 0) < 8000 then return end
        cc.tries = cc.tries + 1
        if cc.tries > 12 then cc_reset("no name was accepted"); report_error("create_failed", "12 names refused in a row"); return end
        cc.from_server = srv ~= nil and not cc.refused[string.lower(srv)]
        local want = cc.from_server and srv or gen_name(cc.tries > 2)
        cc.want = want
        cc.ty = typing_start(cmd, have[5000], want, t)
        if cc.ty then cc.phase, cc.t = "typing", t; return end
        local okt, done = pcall(function() return have[5000]:set_text(want) end)
        if not (okt and done) then log_once("cc_name", "the name box refused the text", 10000) end
        submit_name(cc, have, want, t)
        return
    end
    if cc.phase == "typing" then
        if not typing_step(cc.ty, t) then return end
        -- last key is up: look the name over before OK, like a person would
        if not cc.ok_at then cc.ok_at = t + 150 + lognorm(450, 0.5); return end
        if t < cc.ok_at then return end
        local want = cc.want
        local okg, got = pcall(function() return have[5000]:get_text() end)
        if okg and got == want then
            st.type_fails = 0
        else
            st.type_fails = (st.type_fails or 0) + 1
            log("create: typed text came out as " .. tostring(okg and got) .. ", wanted " .. tostring(want) .. " -> pasted instead")
            if st.type_fails >= TYPE_MAX_TRIES and not st.type_broken then
                st.type_broken = true
                log_once("type_broken", "typing keys does not reach the name box: names are pasted (set_text) from now on", 60000)
            end
            pcall(function() return have[5000]:set_text(want) end)
        end
        submit_name(cc, have, want, t)
        return
    end
    if cc.phase == "verdict" or cc.phase == "closing" then
        local nc = st.pk.name_check
        if cc.phase == "verdict" and nc and nc.t >= cc.t and same_name(nc.name, cc.name) and not cc.coded then
            cc.coded = true
            if nc.code == 0 then
                log("create: name " .. tostring(cc.name) .. " available (0x00)")
            elseif nc.code == 0x7C then
                log("create: name " .. tostring(cc.name) .. " checked too quickly (0x7C): again in a moment")
                cc.again = true
            else
                log(string.format("create: name %s refused (0x%02X)", tostring(cc.name), nc.code))
                cc.refused = cc.refused or {}
                if cc.from_server and not cc.refused[string.lower(tostring(cc.name))] then
                    st.outbox[#st.outbox + 1] = { event = "name_taken", name = cc.name, code = string.format("0x%02X", nc.code) }
                end
                cc.refused[string.lower(tostring(cc.name))], cc.refused_t = true, t
            end
        end
        local box, bh = find_box()
        if box then
            cc.box_at = cc.box_at or t
            if t - cc.box_at < 800 then return end
            if bh[1000] then
                local how = press_box_ok(box, bh)
                cc.phase, cc.t, cc.box_at = "wait_done", t, nil
                log("create: name available -> OK (" .. tostring(how) .. ")")
                return
            end
            if cc.phase == "verdict" then
                cc.enters = 1
                send_enter(box, 1)
                cc.phase, cc.t = "closing", t
                log("create: name " .. tostring(cc.name) .. " refused")
                cc.refused = cc.refused or {}
                if not cc.again and cc.from_server and not cc.refused[string.lower(tostring(cc.name))] then
                    st.outbox[#st.outbox + 1] = { event = "name_taken", name = cc.name, code = "box" }
                end
                if not cc.again then cc.refused[string.lower(tostring(cc.name))], cc.refused_t = true, t end
            elseif t - cc.t > 1200 then
                cc.enters = (cc.enters or 0) + 1
                send_enter(box, cc.enters)
                cc.t = t
            end
            return
        end
        cc.box_at = nil
        if cc.phase == "closing" then
            if cc.again then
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
        if t - cc.t > 6000 and not cc.asked then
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
        elseif t - cc.t > 4000 then
            cc.oks = cc.oks + 1
            if cc.oks > 4 then cc.phase, cc.t = "name", t; return end
            click(have[2001]); cc.phase, cc.t = "verdict", t
            log("create: still on the creation screen -> OK again")
        end
        return
    end
end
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
        local page = find_page({ 2001, 2002, 2003 })
        local okl, list = pcall(function() return page and page:get_list() end)
        list = okl and list or nil
        local key = string.lower(tostring(cmd.charName))
        if not st.ways[key] then
            local w, moves = {}, target and target.index ~= 0
            if target and slot_xy(target.index) then
                w = { "slot", "slot" }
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
            elseif t - lg.listed > 3000 then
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
                lg.phase, lg.t = "answer", t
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
        if type(n) ~= "number" then return end
        local _, have = find_page({ 2001, 2002, 2003 })
        if have and enabled(have[2001]) and click(have[2001]) then
            lg.phase, lg.t = "answer", t
            log("login: Select a character")
        elseif t - lg.t > 15000 then
            lg.phase, lg.t = "front", t
        end
        return
    end
    if lg.phase == "answer" then
        local box, sz = any_box()
        if box then
            if t - lg.t >= 1000 then
                local pick = sz.width >= 300 and sz.width <= 360 and sz.height >= 210 and sz.height <= 260
                if not pick and lg.picked and type(n) == "number" and not lg.refused_now then
                    lg.refused_now = true
                    lg.refused = (lg.refused or 0) + 1
                    log("login: refused at character select (a " .. tostring(sz.width) .. "x" .. tostring(sz.height) ..
                        " notice after Select): the game did not let " .. tostring(cmd.charName) .. " in (" .. tostring(lg.refused) .. ")")
                    st.outbox[#st.outbox + 1] = { event = "error", code = "login_refused", msg = "the game did not let " .. tostring(cmd.charName) ..
                                                  " in at character select (" .. tostring(sz.width) .. "x" .. tostring(sz.height) .. " notice)" }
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
        if lg.refused_now and type(n) == "number" then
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
        if t - lg.t > 15000 and type(n) == "number" then
            lg.tries = lg.tries + 1
            lg.phase, lg.t = "front", t
        end
        return
    end
end
local function play_login(cmd)
    local step = core.login.get_step()
    if CREATE_MODE == "click" and not st.cc and not st.lg then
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
    local n = core.login.get_char_count and core.login.get_char_count()
    if type(n) == "number" then st.char_count = n end
    if CREATE_MODE == "click" and cmd.action == "level" and (cmd.needCreate or (st.cc and st.cc.phase == "done")) then
        if cmd.needCreate then click_create(cmd, step, n); return end
    end
    if st.lg and LOGIN_BY_CLICKS and not cmd.needCreate and cmd.charName and cmd.charName ~= "" then
        click_login(cmd, n)
        return
    end
    if st.refused_until and now_ms() < st.refused_until and LOGIN_BY_CLICKS and not cmd.needCreate then
        log_once("refused_wait", "login refused twice: waiting 10 min before the next try", 600000)
        return
    end
    if type(n) ~= "number" and step ~= 2 then return end
    if cmd.action == "level" and cmd.needCreate then
        create_flow(cmd)
        return
    end
    st.cc = nil
    if st.created_name or st.create_state then
        st.created_name, st.create_state = nil, nil
        core.autochar.cancel()
    end
    if not cmd.charName or cmd.charName == "" then
        report_error("no_char", "no character known for this account")
        return
    end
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
    return t - st.field_since < 2500
end
local function play_field(cmd)
    local player = core.object_manager.get_local_player()
    if not player or not player:is_valid() then return end
    local name = player:get_name()
    if field_popup() then return end
    if cmd.action == "level" and cmd.needCreate and st.create_state and st.cc and st.created_name then
        if due("created_report", 3000) then report({ event = "char_created", charName = st.created_name, class = cmd.class }) end
        return
    end
    if cmd.action == "level" and cmd.needCreate and st.create_state and CREATE_MODE ~= "click" then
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
        if CREATE_MODE == "click" then safe_logout("next character"); return end
        if not job_profile_ready(cmd.createProfile or cmd.profile) then return end
        if not park_login_slot() then return end
        if due("logout", RETRY_MS) then core.logout() end
        return
    end
    st.lg = nil
    if cmd.charName and cmd.charName ~= "" and not same_name(name, cmd.charName) then
        if LOGIN_BY_CLICKS and not st.wrong_seen then
            st.wrong_seen = true
            local k = string.lower(tostring(cmd.charName))
            st.wrong[k] = (st.wrong[k] or 0) + 1
            log("login landed on " .. tostring(name) .. " instead of " .. tostring(cmd.charName) .. " (" .. tostring(st.wrong[k]) .. ")")
        end
        if LOGIN_BY_CLICKS then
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
        if not job_profile_ready(want) then return end
        if st.profile_reported ~= want then
            st.profile_reported = want
            report({ event = "profile_set", profile = want })
        end
    end
end
local function gather_fail(g, why)
    g.state, g.why, g.failed = "failed", why, true
    log_once("gather_fail", "gather failed: " .. tostring(why), 60000)
end
local function gather_end()
    local g = st.g
    st.g = nil
    if g and g.rush_at then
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
    if type(core.is_auto_selling) == "function" and core.is_auto_selling() then
        g.state, g.why = "wait", "selling"
        return
    end
    if core.is_evading() then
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
        if t < g.ch_next or t - st.g_ch_last < GATHER_RETRY_MS then return end
        if g.ch_tries >= GATHER_CH_TRIES then
            return gather_fail(g, g.ch_rejected and "channel_rejected" or "channel_not_changed")
        end
        g.ch_tries, st.g_ch_last = g.ch_tries + 1, t
        g.ch_next = t + GATHER_RETRY_MS + math.random(0, GATHER_JITTER_MS)
        local ok = core.change_channel(ch)
        g.ch_rejected = (ok ~= true)
        g.state, g.why = "channel", g.ch_rejected and "rejected" or nil
        log("gather: change to channel " .. tostring(ch) .. (g.ch_rejected and " rejected" or " asked") .. " (try " .. tostring(g.ch_tries) .. ")")
        return
    end
    if rs.rushing and rs.destination == map_id then
        if rs.action == "no_route" or rs.action == "npc_required" then
            core.rusher.stop()
            return gather_fail(g, rs.action)
        end
        if rs.action ~= "interrupted" then
            g.state, g.why = "moving", nil
            return
        end
    end
    if g.rush_at then
        if t - g.rush_at < 3000 then return end
        if not rs.rushing and rs.last_destination == map_id and rs.stop_reason == "no_route" then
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
local XF_DROP_MS  = 900
local XF_REACH_MS = 40000
local XF_NEAR_X, XF_NEAR_Y = 10, 60
local XF_CLEAR_MS = 2000
local function xf_end(x, state, why)
    x.state, x.why, x.done = state, why, true
    log("dropxfer " .. state .. (why and (": " .. why) or "") .. " (" .. tostring(x.n) .. " items, " .. tostring(x.drops) .. " drops)")
end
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
        x = { id = cmd.id, state = "wait", n = 0, drops = 0, tx = cmd.x, ty = cmd.y, next_at = 0, same = 0 }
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
    if who then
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
    x.n = x.total0 - total
    if not it then return xf_end(x, "done") end
    local key = tostring(it.tab_id) .. ":" .. tostring(it.position) .. ":" .. tostring(it.count)
    if key == x.last_key then
        x.same = x.same + 1
        if x.same >= 6 then return xf_end(x, "failed", "drop_refused") end
    else
        x.same = 0
    end
    x.last_key = key
    x.state, x.why = "dropping", nil
    x.drops = x.drops + 1
    local sent = pcall(core.inventory.change_slot_position, it.tab_id, it.position, 0, it.count)
    if not sent then return xf_end(x, "failed", "drop_refused") end
end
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
    x.n = math.max(0, x.meso0 - meso)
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
    if not best then return sx_end(x, "done") end
    if x.last_meso == meso then x.same = x.same + 1 else x.same = 0 end
    if x.same >= 4 then return sx_end(x, "failed", "buy_refused" .. (x.last_err and (":" .. tostring(x.last_err)) or "")) end
    local okb, sent, err = pcall(ps.buy, best.slot, 1)
    x.last_meso = meso
    if okb then x.last_err = err else x.last_err = "error" end
    if okb and sent == false and (err == "inventory_full" or err == "restricted" or err == "own_shop") then return sx_end(x, "failed", err) end
    x.drops, x.state, x.why = x.drops + 1, "buying", nil
end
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
    if ROLE == "tower" then return end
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
        if (stage ~= core.stage.FIELD) and due("stage_diag", 15000) then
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
        if stage == core.stage.FIELD then play_gather(cmd) end
    elseif a == "dropxfer" then
        if stage == core.stage.FIELD then play_dropxfer(cmd) end
    elseif a == "shopxfer" then
        if stage == core.stage.FIELD then play_shopxfer(cmd) end
    end
end
local function run_ops()
    if not st.op_cur then
        if #st.ops == 0 or not due("op", 1100) then return end
        st.op_cur = table.remove(st.ops, 1)
        st.op_cur.stage, st.op_cur.t = "start", now_ms()
    end
    local o = st.op_cur
    if now_ms() - o.t > 45000 then return finish_op(false, "controller_timeout") end
    if o.op == "create" then
        if o.stage == "start" then
            log("create op: " .. tostring(o.name or o.login))
            for _, p in ipairs(core.game_profiles.list() or {}) do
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
            if o.settings and o.settings ~= "" then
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
            if prof and prof.running then return finish_op(false, "running") end
            if prof and prof.proxy_id == o.proxy_id then return finish_op(true) end
            local req, why = core.game_profiles.update(o.profile, { proxy_id = o.proxy_id })
            if not req then return finish_op(false, why) end
            o.stage, o.req = "updating", req
        end
        return
    end
    if o.op == "delete" then
        if o.stage ~= "start" then return end
        if core.game_profiles.list() == nil then return finish_op(false, "busy") end
        local prof = core.game_profiles.get(o.profile)
        if not prof then return finish_op(false, "not_found") end
        if not same_name(prof.name, o.name) then return finish_op(false, "name_mismatch") end
        if prof.running or prof.is_current then return finish_op(false, "running") end
        local req, why = core.game_profiles.delete(o.profile)
        if not req then return finish_op(false, why) end
        o.stage, o.req = "deleting", req
        return
    end
    if o.op == "update" then
        if o.stage ~= "start" then return end
        if core.game_profiles.list() == nil then return finish_op(false, "busy") end
        local prof = core.game_profiles.get(o.profile) or extra_profile(o.profile)
        if not prof then return finish_op(false, "not_found") end
        local ch, want, n = {}, o.changes, 0
        local named = want.name ~= nil and prof.name == (o.after or want.name)
        if not named and not same_name(prof.name, o.expect) then return finish_op(false, "name_mismatch") end
        if prof.running or prof.is_current then return finish_op(false, "running") end
        if want.name ~= nil and not named and prof.name ~= want.name then ch.name = want.name; n = n + 1 end
        if want.proxy_id ~= nil and (prof.proxy_id or 0) ~= want.proxy_id then ch.proxy_id = want.proxy_id; n = n + 1 end
        if want.settings_profile_id ~= nil and (prof.settings_profile_id or 0) ~= want.settings_profile_id then
            ch.settings_profile_id = want.settings_profile_id; n = n + 1
        end
        if n == 0 then return finish_op(true) end
        local req, why = core.game_profiles.update(o.profile, ch)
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
local seeded = false
local function tick(stage)
    if not seeded then seeded = true; pcall(function() math.randomseed(math.floor((core.get_update_time() or 0) % 2147483647)) end) end
    local prev = clock_t
    clock_t = read_clock()
    if prev and clock_t < prev - 2000 then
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
function on_packet_send(packet)
    pcall(function()
        local op = packet:get_opcode()
        if op == 0x0079 then
            packet:set_offset(4); packet:decode_4()
            st.pk.login = { name = packet:decode_string(), t = now_ms() }
            local want = st.cmd and st.cmd.charName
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
    local ok, err = pcall(tick, stage)
    if not ok then log_once("tick", "error: " .. tostring(err), 10000) end
end
function on_unload(reason)
    st.cmd, st.g = nil, nil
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
