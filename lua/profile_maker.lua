plugin = {
    name = "Profile Maker",
    version = "0.1.0",
    author = "VXNQR",
    description = "Makes the 생성 / 육성 settings profiles from the current settings, one button per profile. Sends nothing to any server.",
    load = true,
}

-- How to use (Lua tab > panel "프로필 만들기"):
--   1. Run it in a game whose current settings should be copied (Farm Worker ON there, so every new profile has it ON too).
--   2. Set Auto Char's stat target in the web menu first (Autos > Auto Login > AUTO CHAR > 능력치 = Target, STR/DEX/INT/LUK),
--      then press the button of the creation profile that uses those numbers. Change the numbers, press the next one.
--   3. Every button also sets, before saving: Auto Login on, character slot 6 (an empty slot), timed logout off, automatic
--      character creation off. Nothing else is changed.
--   4. A name that already exists is left alone (no "(1)" copies). The new profile appears in the list a moment later.
-- The stat numbers cannot be set from Lua (Violet has no setting path for them): they are copied from what the menu shows now.

local PANEL = "프로필 만들기"
local PROFILES = {
    { name = "생성-전사",   hint = "능력치 Target: STR 12 / DEX 5 / INT 4 / LUK 4" },
    { name = "생성-씨프",   hint = "능력치 Target: LUK 12 / DEX 5 / STR 4 / INT 4" },
    { name = "생성-어쌔신", hint = "능력치 Target: LUK 12 / DEX 5 / STR 4 / INT 4" },
    { name = "생성-궁수",   hint = "능력치 Target: DEX 12 / STR 5 / INT 4 / LUK 4" },
    { name = "전사",   hint = "육성: 사냥 설정은 만든 뒤 그 프로필에서 맞춰요" },
    { name = "씨프",   hint = "육성: 사냥 설정은 만든 뒤 그 프로필에서 맞춰요" },
    { name = "어쌔신", hint = "육성: 사냥 설정은 만든 뒤 그 프로필에서 맞춰요" },
    { name = "궁수",   hint = "육성: 사냥 설정은 만든 뒤 그 프로필에서 맞춰요" },
}

local status = core.ui.static_text{ id = "status", panel = PANEL, text = "버튼을 누르면 지금 설정을 복사해 그 이름의 프로필을 만들어요.", style = "body" }
local have_text = core.ui.static_text{ id = "have", panel = PANEL, text = "", style = "body" }
for i, p in ipairs(PROFILES) do
    p.btn = core.ui.button{ id = "make" .. i, label = p.name .. " 만들기", panel = PANEL, tooltip = p.hint }
end

local function exists(name)
    for _, x in ipairs(core.profiles.list() or {}) do
        if x.name == name then return true end
    end
    return false
end

local function set(path, value)
    local ok, res = pcall(core.set_setting, path, value)
    if not (ok and res) then core.log_error("[profile maker] could not set " .. path .. ": " .. tostring(res)) end
end

local function make(p)
    if exists(p.name) then
        status:set_text(p.name .. ": 이미 있어요 (그대로 둠)")
        return
    end
    set("autos.auto_login.enabled", true)
    set("autos.auto_login.char_index", 6)
    set("autos.auto_login.timed_logout", false)
    if core.autochar and core.autochar.disable then pcall(core.autochar.disable) end
    local ok = core.profiles.save_as(p.name)
    status:set_text(p.name .. (ok and ": 만드는 중 (잠시 뒤 목록에 나와요)" or ": 보내지 못했어요 (잠시 뒤 다시 눌러 주세요)"))
    core.log("[profile maker] save_as " .. p.name .. " -> " .. tostring(ok))
end

local last = -1e9
function on_tick(stage)
    local ok, err = pcall(function()
        for _, p in ipairs(PROFILES) do
            if p.btn:pressed() then make(p) end
        end
        local t = core.get_update_time()
        if t - last >= 3000 then
            last = t
            local got, miss = {}, {}
            for _, p in ipairs(PROFILES) do
                if exists(p.name) then got[#got + 1] = p.name else miss[#miss + 1] = p.name end
            end
            have_text:set_text("있음: " .. (#got > 0 and table.concat(got, ", ") or "없음") .. "  |  없음: " .. (#miss > 0 and table.concat(miss, ", ") or "없음"))
        end
    end)
    if not ok then core.log_error("[profile maker] " .. tostring(err)) end
end
