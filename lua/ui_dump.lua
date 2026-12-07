plugin = {
    name = "UI Dump",
    version = "0.3.0",
    author = "VXNQR",
    description = "Diagnostic: lists the game windows, their controls and self-drawn lists (count, selected), the character list at character select, and the mouse position of every left click, in the console. Reads only, clicks nothing, sends nothing.",
    load = true,
}

-- Run this ALONE on the character-creation screen (turn the Farm Worker off). It writes to the console only.
local last_sig, last_t = "", 0
local was_down = false

local function log_click(stage)          -- where a left click landed (game window client area), with the login step
    local ok, down = pcall(core.input.is_key_down, 0x01)
    down = ok and down or false
    if down and not was_down then
        local okp, p = pcall(core.input.get_mouse_position)
        local step = "?"
        pcall(function() step = tostring(core.login.get_step()) end)
        if okp and type(p) == "table" then
            core.log("[uidump] CLICK x=" .. tostring(p.x) .. " y=" .. tostring(p.y) .. " step=" .. step .. " stage=" .. tostring(stage))
        end
    end
    was_down = down
end

local function pos(o)
    local ok, p = pcall(function() return o:get_position() end)
    if ok and type(p) == "table" then return tostring(p.x) .. "," .. tostring(p.y) end
    return "?"
end

local function size(o)
    local ok, s = pcall(function() return o:get_size() end)
    if ok and type(s) == "table" then return tostring(s.width) .. "x" .. tostring(s.height) end
    return "?"
end

local function dump_window(w, depth, lines)
    local function g(f) local ok, v = pcall(function() return w[f](w) end); return ok and tostring(v) or "?" end
    lines[#lines + 1] = string.rep("  ", depth) .. "WINDOW h=" .. g("get_handle") .. " kind=" .. g("get_kind") .. " ui_type=" .. g("get_ui_type") ..
        " res=" .. g("get_resource_path") .. " pos=" .. pos(w) .. " size=" .. size(w) .. " enabled=" .. g("is_enabled")
    local okc, controls = pcall(function() return w:get_controls() end)
    if okc and type(controls) == "table" then
        for _, c in ipairs(controls) do
            local function h(f) local ok, v = pcall(function() return c[f](c) end); return ok and tostring(v) or "?" end
            lines[#lines + 1] = string.rep("  ", depth + 1) .. "ctl id=" .. h("get_id") .. " type=" .. h("get_type") .. " text=[" .. h("get_text") ..
                "] pos=" .. pos(c) .. " size=" .. size(c) .. " visible=" .. h("is_visible") .. " enabled=" .. h("is_enabled")
        end
    end
    local okl, list = pcall(function() return w:get_list() end)
    if okl and list then
        local function l(f) local ok, v = pcall(function() return list[f](list) end); return ok and tostring(v) or "?" end
        lines[#lines + 1] = string.rep("  ", depth + 1) .. "LIST count=" .. l("get_count") .. " selected=" .. l("get_selected")
    end
    local okw, kids = pcall(function() return w:get_child_windows() end)
    if okw and type(kids) == "table" and depth < 4 then
        for _, k in ipairs(kids) do dump_window(k, depth + 1, lines) end
    end
end

function on_tick(stage)
    pcall(log_click, stage)
    local ok, err = pcall(function()
        local now = core.get_update_time()           -- ms (os is not available in Violet scripts)
        if now - last_t < 4000 then return end
        last_t = now
        local lines = {}
        for _, w in ipairs(core.game_ui.get_windows() or {}) do dump_window(w, 0, lines) end
        local okc, chars = pcall(core.login.get_characters)          -- character select: Violet's order (index = place on screen)
        if okc and type(chars) == "table" then
            local parts = {}
            for _, c in ipairs(chars) do parts[#parts + 1] = tostring(c.index) .. ":" .. tostring(c.name) end
            lines[#lines + 1] = "CHARS " .. table.concat(parts, "  ")
        end
        local step = "?"
        pcall(function() step = tostring(core.login.get_step()) end)
        local sig = table.concat(lines, "\n")
        if sig ~= last_sig then
            last_sig = sig
            core.log("[uidump] stage=" .. tostring(stage) .. " login_step=" .. step .. " windows/controls: " .. #lines .. " lines")
            for i = 1, math.min(#lines, 120) do core.log("[uidump] " .. lines[i]) end
        end
    end)
    if not ok then core.log_error("[uidump] error: " .. tostring(err)) end
end
