-- Fake Violet runtime for offline tests. One shared world, one fresh script environment per "client" (game launch).
local M = {}

local CLASSES = { "Hero", "Paladin", "Fire/Poison Mage", "Bishop", "Bowmaster", "Night Lord", "Buccaneer", "Evan", "Luminous", "Shade" }   -- Auto Char's dropdown (GMS labels)
local SETTINGS = { "전사", "씨프", "어쌔신", "궁수", "Classic base" }                                                                          -- the settings profiles of this install
local ACCOUNTS = { { id = 1, name = "acc1" }, { id = 2, name = "acc2" }, { id = 3, name = "acc3" } }

M.world = {
    clock = 0, chars = {}, logs = {}, errors = {}, current = nil, client = nil, spawn_to = nil, spawn_in = 0,
    terminated = false, proxy_updates = {}, switches = {}, created = {}, profile_log = {},
    char_n = 0, finish_logout = false,
}
local W = M.world

local function new_client(acct_id, src, py_post)
    local C = { id = acct_id, stage = "LOGIN", step = 1, ticks = 0, http_q = {}, profile = nil, closing = nil,
        ac = { request = "none" }, sw = nil, char = nil, acct_sw = nil, prof_req = {}, proxies = {} }
    C.proxy_ids = {}
    local stage = { LOGO = 0, LOGIN = 1, FIELD = 2, CASH_SHOP = 3, AUCTION_HOUSE = 4, INTER_STAGE = 5, LOADING = 6, GATEWAY = 7, UNKNOWN = 8 }
    local core = { stage = stage }
    C.stage_num = stage

    function core.get_update_time() return W.clock end
    function core.log(m) W.logs[#W.logs + 1] = m end
    function core.log_error(m) W.errors[#W.errors + 1] = m; W.logs[#W.logs + 1] = "ERR " .. m end
    function core.terminate() W.terminated = true; C.dead = true end
    function core.logout()
        if C.stage == "FIELD" then C.stage, C.step, C.char = "LOGIN", 2, nil; return true end
        return false
    end

    core.http = {}
    function core.http.post(url, body, ctype, headers, cb)
        C.http_q[#C.http_q + 1] = { url = url, body = body, headers = headers, cb = cb }
    end

    core.login = {}
    function core.login.get_accounts()
        local out = {}
        for _, a in ipairs(ACCOUNTS) do out[#out + 1] = { id = a.id, name = a.name, running = (a.id == acct_id), current = (a.id == acct_id) } end
        return out
    end
    function core.login.get_step() if C.stage == "LOGIN" then return C.step end return nil end
    function core.login.get_empty_slot_count()
        if C.stage ~= "LOGIN" or C.step ~= 2 then return nil end
        return 3 - #(W.chars[acct_id] or {})
    end
    function core.login.switch_character(name)
        for _, ch in ipairs(W.chars[acct_id] or {}) do
            if ch.name == name then
                if C.stage == "FIELD" then C.stage, C.step, C.char = "LOGIN", 2, nil end
                C.sw = { state = "logging_in", t = C.ticks, ch = ch }
                return true
            end
        end
        return false, "invalid_character"
    end
    function core.login.get_switch_status() return C.sw and { state = C.sw.state } or nil end
    function core.login.switch_account(id)
        W.switches[#W.switches + 1] = { from = acct_id, to = id }
        C.acct_sw = { state = "accepted" }
        C.closing = { to = id, t = C.ticks }
        return true
    end
    function core.login.get_account_switch_status() return C.acct_sw end

    core.autochar = {}
    function core.autochar.get_classes() return CLASSES end
    function core.autochar.get_status()
        return { request = C.ac.request, last_submitted_name = C.ac.name, name = { code = 0 } }
    end
    function core.autochar.create(opts)                  -- opts and every field of it are optional (the docs); a class that is given must be in the dropdown
        local class = type(opts) == "table" and opts.class or nil
        if class ~= nil then
            local ok = false
            for _, c in ipairs(CLASSES) do if string.lower(c) == string.lower(tostring(class)) then ok = true end end
            if not ok then return false, "unknown class" end
        end
        if C.ac.request == "pending" then return false, "in flight" end
        C.ac = { request = "pending", t = C.ticks, class = class or "(panel)" }
        return true
    end
    function core.autochar.cancel() C.ac = { request = "none" }; return true end

    core.profiles = {}
    function core.profiles.list()
        local out = {}
        for i, c in ipairs(SETTINGS) do out[#out + 1] = { id = i, name = c, active = (C.profile == c) } end
        return out
    end
    function core.profiles.get_active() return C.profile and { id = 1, name = C.profile } or nil end
    function core.profiles.switch(n)
        for _, c in ipairs(SETTINGS) do
            if c == n then C.profile = n; W.profile_log[#W.profile_log + 1] = { acct = acct_id, profile = n }; return true end
        end
        return false
    end

    core.game_profiles = {}
    function core.game_profiles.proxies() return { { id = 7, name = "px-seoul" }, { id = 8, name = "px-tokyo" } } end
    function core.game_profiles.get(id) return { id = id, proxy_id = W.proxy_ids and W.proxy_ids[id] or nil } end
    local req_n = 100
    function core.game_profiles.update(id, changes)
        req_n = req_n + 1
        local rid = req_n
        W.proxy_ids = W.proxy_ids or {}
        C.pending_result = { rid = rid, id = id, changes = changes, t = C.ticks }
        W.proxy_updates[#W.proxy_updates + 1] = { id = id, proxy = changes.proxy_id }
        return rid
    end

    core.object_manager = {}
    function core.object_manager.get_local_player()
        if C.stage ~= "FIELD" or not C.char then return nil end
        local ch = C.char
        return { is_valid = function() return true end, get_name = function() return ch.name end, get_level = function() return ch.level end }
    end

    local env = setmetatable({ core = core }, { __index = _G })
    local f = assert(loadstring(src, "farm_controller"))
    setfenv(f, env)
    f()
    C.env = env
    return C
end

local function run_http(C, py_post)
    local q = C.http_q
    C.http_q = {}
    for _, r in ipairs(q) do
        local status, body = py_post(r.url, r.body, r.headers["Authorization"])
        r.cb({ status = status, body = body, headers = {} })
    end
end

local function advance_game(C)
    C.ticks = C.ticks + 1
    if C.stage == "LOGIN" and C.step == 1 and C.ticks >= 5 then C.step = 2 end
    if C.ac.request == "pending" and C.ticks - C.ac.t >= 5 then
        W.char_n = W.char_n + 1
        local nm = "Char" .. W.char_n
        W.chars[C.id] = W.chars[C.id] or {}
        table.insert(W.chars[C.id], { name = nm, level = 1, class = C.ac.class })
        W.created[#W.created + 1] = { acct = C.id, class = C.ac.class, name = nm }
        C.ac = { request = "created", name = nm, class = C.ac.class }
    end
    if C.sw and C.sw.state == "logging_in" and C.ticks - C.sw.t >= 3 then
        C.sw.state = "done"
        C.stage, C.char = "FIELD", C.sw.ch
    end
    if C.stage == "FIELD" and C.char and C.profile and C.ticks % 2 == 0 then C.char.level = C.char.level + 1 end
    if C.pending_result and C.ticks - C.pending_result.t >= 2 then
        local pr = C.pending_result
        C.pending_result = nil
        W.proxy_ids[pr.id] = pr.changes.proxy_id
        if C.env.on_game_profile_result then C.env.on_game_profile_result(pr.rid, { ok = true }) end
    end
    if C.closing and C.ticks - C.closing.t >= 3 then
        W.spawn_to = C.closing.to
        C.dead = true
    end
end

function M.start(src, py_post, first_acct)
    W.client = new_client(first_acct, src, py_post)
    W.src, W.py_post = src, py_post
end

function M.step()
    local C = W.client
    W.clock = W.clock + 30
    if not C or C.dead then
        if W.spawn_to then
            local to = tonumber(W.spawn_to) or W.spawn_to
            W.spawn_to = nil
            W.client = new_client(to, W.src, W.py_post)
        end
        return
    end
    run_http(C, W.py_post)
    local stage_val = ({ LOGIN = C.stage_num.LOGIN, FIELD = C.stage_num.FIELD })[C.stage]
    C.env.on_tick(stage_val)
    advance_game(C)
end

return M
