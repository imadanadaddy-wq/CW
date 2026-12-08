-- launch_test.lua : menu to test core.game_profiles.launch / terminate on ONE profile.
-- Purpose: find out on WHICH computer a launched profile opens (the profile's "auto launch computer" setting in Violet).
-- Run this ALONE (turn the farm controller off). Menu: Lua tab > panel "Launch test".
-- Nothing here is sent to any server.

local PANEL = "Launch test"

local profile_dd = core.ui.dropdown{ id = "profile", label = "Profile", panel = PANEL, options = { "(loading...)" }, default = 0 }
local btn_launch = core.ui.button{ id = "launch", label = "Launch", panel = PANEL }
local btn_stop   = core.ui.button{ id = "terminate", label = "Terminate (close)", panel = PANEL, confirm = true }
local btn_ar_on  = core.ui.button{ id = "ar_on", label = "Auto-relaunch ON", panel = PANEL }
local btn_ar_off = core.ui.button{ id = "ar_off", label = "Auto-relaunch OFF", panel = PANEL }
local btn_reload = core.ui.button{ id = "reload", label = "Reload profile list", panel = PANEL }
local status     = core.ui.static_text{ id = "status", panel = PANEL, text = "waiting for the profile list ...", style = "body" }

local ids = {}          -- dropdown index (1-based) -> profile id
local pending = {}      -- request id -> "launch" | "terminate"
local last_running = {} -- profile id -> bool, to log running changes
local loaded = false

local function say(text)
    status:set_text(text)
    core.log("[launch_test] " .. text)
end

local function fill()
    local list = core.game_profiles.list()
    if not list then return false end
    local names = {}
    ids = {}
    for i, p in ipairs(list) do
        ids[i] = p.id
        names[i] = p.name .. (p.running and "  [running]" or "") .. (p.auto_relaunch and "  [auto]" or "")
    end
    if #names == 0 then names = { "(no profiles)" } end
    profile_dd:set_options(names)
    say(#ids .. " profiles loaded. Pick one, then press Launch.")
    return true
end

local function selected()
    local i = profile_dd:get_index() + 1
    local id = ids[i]
    if not id then return nil end
    return id, core.game_profiles.get(id)
end

function on_tick(stage)
    if not loaded then
        loaded = fill()
    elseif btn_reload:pressed() then
        fill()
    end
    if not loaded then return end

    if btn_launch:pressed() then
        local id, p = selected()
        if not id then say("pick a profile first")
        else
            local req, why = core.game_profiles.launch(id)
            if req then pending[req] = "launch"; say("launch queued for '" .. tostring(p and p.name) .. "' (request " .. req .. ") - watch which PC it opens on")
            else say("launch not sent: " .. tostring(why)) end
        end
    end
    if btn_stop:pressed() then
        local id, p = selected()
        if not id then say("pick a profile first")
        else
            local req, why = core.game_profiles.terminate(id)
            if req then pending[req] = "terminate"; say("terminate queued for '" .. tostring(p and p.name) .. "' (request " .. req .. ")")
            else say("terminate not sent: " .. tostring(why)) end
        end
    end

    for _, pair in ipairs({ { btn_ar_on, true }, { btn_ar_off, false } }) do
        if pair[1]:pressed() then
            local id, p = selected()
            if not id then say("pick a profile first")
            else
                local req, why = core.game_profiles.update(id, { auto_relaunch = pair[2] })
                if req then pending[req] = "auto_relaunch=" .. tostring(pair[2]); say("auto_relaunch=" .. tostring(pair[2]) .. " sent for '" .. tostring(p and p.name) .. "'")
                else say("update not sent: " .. tostring(why)) end
            end
        end
    end

    -- log when a profile starts / stops running anywhere on the account
    for _, p in ipairs(core.game_profiles.list() or {}) do
        local was = last_running[p.id]
        if was ~= nil and was ~= p.running then
            core.log("[launch_test] '" .. p.name .. "' is now " .. (p.running and "RUNNING" or "stopped"))
        end
        last_running[p.id] = p.running
    end
end

function on_game_profile_result(request_id, r)
    local kind = pending[request_id]
    if not kind then return end
    pending[request_id] = nil
    if r.ok then say(kind .. " accepted by Violet (the game may take a moment to open)")
    else say(kind .. " failed: " .. tostring(r.error) .. (r.message and (" - " .. r.message) or "")) end
end
