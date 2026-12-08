plugin = {
    name = "UI Dump",
    version = "0.4.0",
    author = "VXNQR",
    description = "Diagnostic: lists the game windows, their controls and self-drawn lists (count, selected), the character list at character select, and the mouse position of every left click, in the console. Click test at character select: F8 clicks where your second-last click was (window:click_at), F9 the same with mouse window messages. Nothing else is clicked; no packets are sent.",
    load = true,
}

-- Run this ALONE on the character-creation screen (turn the Farm Worker off). It writes to the console only.
local last_sig, last_t = "", 0
local was_down = false
local keys_down = {}
local clicks = {}                        -- the last left clicks at character select: { x, y (client), px, py (on the select page) }
local up_due = nil                       -- F9: the button-up message goes out on the next tick

local function select_page()            -- the character select page on screen: buttons 2001 / 2002 / 2003, near the top left
    for _, w in ipairs(core.game_ui.get_windows() or {}) do
        local okp, p = pcall(function() return w:get_position() end)
        if okp and p and p.y >= 0 and p.y <= 120 and p.x >= 0 and p.x <= 300 then
            local have = {}
            for _, c in ipairs(w:get_controls() or {}) do have[c:get_id()] = true end
            if have[2001] and have[2002] and have[2003] then return w, p end
        end
    end
    return nil
end

local function log_click(stage)          -- where a left click landed (game window client area), with the login step
    local ok, down = pcall(core.input.is_key_down, 0x01)
    down = ok and down or false
    if down and not was_down then
        local okp, p = pcall(core.input.get_mouse_position)
        local step = "?"
        pcall(function() step = tostring(core.login.get_step()) end)
        if okp and type(p) == "table" then
            local page, pp = nil, nil
            pcall(function() page, pp = select_page() end)
            local rel = ""
            if page and pp then
                rel = " page=" .. tostring(p.x - pp.x) .. "," .. tostring(p.y - pp.y)
                clicks[#clicks + 1] = { x = p.x, y = p.y, px = p.x - pp.x, py = p.y - pp.y }
                if #clicks > 4 then table.remove(clicks, 1) end
            end
            core.log("[uidump] CLICK x=" .. tostring(p.x) .. " y=" .. tostring(p.y) .. " step=" .. step .. " stage=" .. tostring(stage) .. rel)
        end
    end
    was_down = down
end

local function pressed(vk)              -- true once when the key goes down
    local ok, down = pcall(core.input.is_key_down, vk)
    down = ok and down or false
    local edge = down and not keys_down[vk]
    keys_down[vk] = down
    return edge
end

local function click_test()             -- F8 / F9 at character select: click where the second-last click was
    if up_due then
        pcall(core.input.call_wndproc, 0x0202, 0x0000, up_due)
        core.log("[uidump] TEST F9: button up sent")
        up_due = nil
    end
    local f8, f9 = pressed(0x77), pressed(0x78)
    if not (f8 or f9) then return end
    local target = clicks[#clicks - 1]
    if not target then core.log("[uidump] TEST: click two characters first (the test clicks the first of the two)"); return end
    if f8 then
        local page = select_page()
        if not page then core.log("[uidump] TEST F8: the character select page is not on screen"); return end
        local okc, r, e = pcall(function() return page:click_at(target.px, target.py) end)
        core.log("[uidump] TEST F8 click_at(" .. tostring(target.px) .. "," .. tostring(target.py) .. "): " .. tostring(okc and r) .. " " .. tostring(okc and e or r))
    else
        local lp = target.y * 65536 + target.x
        pcall(core.input.call_wndproc, 0x0200, 0x0000, lp)
        local okc, r = pcall(core.input.call_wndproc, 0x0201, 0x0001, lp)
        up_due = lp
        core.log("[uidump] TEST F9 mouse messages at " .. tostring(target.x) .. "," .. tostring(target.y) .. ": " .. tostring(okc and r))
    end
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
    local okt, et = pcall(click_test)
    if not okt then core.log_error("[uidump] test error: " .. tostring(et)) end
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
