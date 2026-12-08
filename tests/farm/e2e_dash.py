"""Headless-browser check of the dashboard (MAIN / 스케줄 / PROFILE / MESO). Run: python3 tests/farm/e2e_dash.py [--shots DIR] (needs playwright + chromium)."""
import json, os, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); PORT = 8796; TOKEN = "tok-abc"; BASE = f"http://127.0.0.1:{PORT}"
SHOTS = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
DATA = tempfile.mkdtemp()
with open(os.path.join(DATA, "market.json"), "w", encoding="utf-8") as fh:      # prices as the server stored them after a copy (no network in this test)
    json.dump({"v": 1, "fetchedAt": int(time.time() * 1000) - 3600_000, "updatedAt": "2026-12-05T15:00:56+00:00", "items": [
        {"n": "Iron Ore", "s": "iron-ore", "k": "Etc", "p": 240, "p25": 222, "p75": 250, "sold": 59415, "asks": 4477, "ask": 249, "sellers": 928, "last": "2026-12-05T14:31:09Z"},
        {"n": "Orange Potion", "s": "orange-potion", "k": "Use", "p": 139, "p25": 135, "p75": 140, "sold": 43860, "asks": 601, "ask": 139, "sellers": 835},
        {"n": "Emerald Earrings", "s": "emerald-earrings", "k": "Equips", "p": 9999, "sold": 32188},
        {"n": "Hat Accuracy Scroll: Greater", "k": "Use", "p": 4000, "p25": 3400, "p75": 4999, "sold": 35008},
        {"n": "<b id=inj>Bold</b>", "k": "Etc", "p": 5, "sold": 9},
        {"n": "Joke Price Hat", "k": "Equips", "p": 499999999, "sold": 1}]}, fh)
env = dict(os.environ, MARKET_URL="", PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(PORT), PROXYCHECK_TOKEN=TOKEN, PROXYCHECK_DATA_DIR=DATA); env.pop("PORT", None); env.pop("FARM_UNLOCK_PATTERN", None)
srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try: urllib.request.urlopen(BASE + "/api/health", timeout=1); break
    except Exception: time.sleep(.1)
def line(i): return f"user{i}@mail.com:PwAcc{i}"
LINES = "\n".join(line(i) for i in range(7))
SECRETS = ("PwAcc", "proxyuser", "proxypass")
HOOK = "https://discord.com/api/webhooks/123456789012345678/" + "z" * 64      # shaped like a webhook; nothing is ever sent to it here
def api(path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=5).read())
sent, urls, statuses, ok = [], [], [], True
def check(c, m):
    global ok; print(("PASS " if c else "FAIL ") + m); ok = ok and bool(c)
def shot(pg, name):
    if SHOTS: pg.wait_for_timeout(250); pg.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)
try:
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_context(viewport={"width": 1900, "height": 1000}, accept_downloads=True).new_page(); errs, dialogs = [], []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("request", lambda r: (urls.append(r.url), sent.append((r.url, r.post_data or "")) if r.method == "POST" else None))
        pg.on("response", lambda r: statuses.append(r.status) if "/api/fleet/state" in r.url else None)
        pg.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
        pg.add_init_script(f"localStorage.setItem('proxycheck-token','{TOKEN}')")
        pg.goto(BASE + "/")
        check([t.inner_text().strip() for t in pg.locator(".tab").all()] == ["MAIN", "스케줄", "PROFILE", "MESO", "통계"], "the screens are MAIN / 스케줄 / PROFILE / MESO / 통계")
        check(pg.title() == "Hyeong dash" and "Hyeong dash" in pg.inner_text(".brand") and pg.inner_text("#page-title") == "MAIN", "the dashboard is called Hyeong dash")
        imgs = pg.evaluate("Array.from(document.images).filter((i) => i.offsetParent !== null).map((i) => [i.getAttribute('src'), i.complete && i.naturalWidth > 0])")
        check({"/logo.png", "/hyeong.png", "/meso.png"} <= {s for s, ok in imgs} and all(ok for s, ok in imgs), f"the Violet mark, the owner's symbol and the meso icon load ({imgs})")
        check([b.inner_text().strip() for b in pg.locator("#view-profile [data-sub]").all()] == ["계정", "프록시", "그룹", "기존 프로필", "밴 관리", "프록시 검사"]
              and [b.inner_text().strip() for b in pg.locator("#view-meso [data-sub]").all()] == ["보유", "그룹 수익", "시세", "이전"]
              and [b.inner_text().strip() for b in pg.locator("#view-sched [data-sub]").all()] == ["하루 흐름", "PC · 세션", "진행", "설정"], "inner tabs: PROFILE holds 밴 관리 and 프록시 검사, MESO holds 보유 / 그룹 수익 / 시세 / 이전")
        check(pg.locator("#copy-token").count() == 0, "no token copy button")
        pg.click("#mark", click_count=3); pg.wait_for_selector("#toast.on")
        check(pg.inner_text("#toast") in ("토큰 복사됨", "복사 실패"), "the logo clicked three times copies the token")
        check(pg.locator("#tt-box, #tt-start, #xf-meso, #xf-keep").count() == 0, "the trade-window test and the meso drop are gone from the page")
        check(pg.locator("#view-main").is_visible(), "MAIN opens first")
        pg.wait_for_selector("#main-alerts .guide"); check("처음이면" in pg.inner_text("#main-alerts"), "MAIN: empty state shows the setup steps")

        # ---- 스케줄 › PC · 세션 ----
        pg.click('.tab[data-view="sched"]'); pg.click('[data-sub="pcs"]')
        pg.fill("#fleet-pc-no", "1"); pg.fill("#fleet-pc-sessions", "2"); pg.click("#fleet-pc-add")
        pg.wait_for_selector(".fleet-pc")

        # ---- 관리 › 계정: paste, counts only ----
        pg.click('.tab[data-view="profile"]'); pg.wait_for_selector("#pxa-panel")
        check(pg.locator("#pxa-go").is_visible() and pg.locator("#pxa-stop").is_visible(), "PROFILE › 계정: the panel that puts group proxies on existing profiles is there")
        pg.fill("#raw", LINES)
        pg.press("#raw", "Control+Enter"); pg.wait_for_selector("#fleet-import-msg:has-text('총 7')", timeout=6000)
        pg.wait_for_selector("#acct-tiles .tile")
        check([t.inner_text() for t in pg.locator("#acct-tiles .tile b").all()] == ["7", "0", "7", "0", "0"], "계정: 5 summary counts (registered / grouped / unplaced / banned / linked)")
        check("user0@mail.com" not in pg.inner_text("#sub-accounts"), "계정: no per-account list")
        check(pg.locator("#acct-clean button").count() == 5, "계정: 5 cleanup buttons")
        # ---- 관리 › 프록시 ----
        pg.click('button[data-sub="proxies"]'); pg.fill("#proxy-raw", "9.9.9.1:8080:proxyuser:proxypass\n9.9.9.2:8081\n9.9.9.3:82\n9.9.9.4:83:proxyuser:proxypass\nbad")
        pg.click("#pool-add"); pg.wait_for_selector("#pool-msg:has-text('총 4개')", timeout=6000)
        pg.wait_for_selector("#proxy-tiles .tile")
        check([t.inner_text() for t in pg.locator("#proxy-tiles .tile b").all()] == ["4", "0", "4", "0", "0"], "프록시: 5 summary counts")
        check("9.9.9.1" not in pg.inner_text("#sub-proxies"), "프록시: no per-proxy list")

        # ---- 관리 › 그룹: counted creation ----
        pg.click('button[data-sub="groups"]')
        pg.wait_for_selector("#group-lines .guide")
        pg.fill("#mk-3", "1"); pg.wait_for_selector("#mk-total:has-text('부족 2')")
        check("세션 3개" in pg.inner_text("#mk-total") and "계정 9" in pg.inner_text("#mk-total").replace("\n", " "), "그룹: totals needed are shown")
        check(pg.locator("#group-make").is_disabled() and "부족해서" in pg.inner_text("#group-make"), "그룹: creation is blocked while short, with the missing amount")
        r = api("/api/fleet/group", {"action": "create", "b3": 1})
        check(r.get("error") == "short" and r["short"] == {"accounts": 2, "proxies": 0}, "그룹: the server refuses too (short 2 accounts)")
        pg.fill("#mk-3", "0"); pg.fill("#mk-1", "2"); pg.wait_for_selector("#group-make:not([disabled])")
        pg.press("#mk-1", "Enter"); pg.wait_for_selector("#group-msg:has-text('세션 2개')", timeout=6000)
        pg.wait_for_selector(".gc")
        check([c.inner_text() for c in pg.locator(".gc").all()] == ["1-1", "2-1"], "그룹: only the requested 2 were made, named 묶음-세션")
        check("@" not in pg.inner_text("#group-lines") and "9.9.9." not in pg.inner_text("#group-lines"), "그룹: list shows number chips only")
        check(api("/api/fleet/state?v=manage")["accounts"]["unplaced"] == 1, "그룹: the remaining account stays unplaced")
        pg.click('.gc >> text="1-1"'); pg.wait_for_selector("#group-detail:has-text('user0@mail.com')")
        d = pg.inner_text("#group-detail")
        check("그룹 1-1" in d and "user2@mail.com" in d and "9.9.9.1:8080" in d and "세션 1-1" in d and "가동" in d, "그룹: chip click shows seat, 3 accounts, proxy, status")
        shot(pg, "manage-groups-ok")
        # proxy ban -> only that group drops
        pg.click('#group-detail [data-act="pban"]'); pg.wait_for_selector(".gc.dead")
        check([c.inner_text().strip() for c in pg.locator(".gc").all()] == ["1-1 ✕", "2-1"], "프록시 밴: only that group drops out, the other keeps running")
        pg.wait_for_selector("#group-detail:has-text('프록시 밴으로 빠짐')")
        pg.click('button[data-view="main"]'); pg.wait_for_selector("#alerts-go")
        check("프록시 밴으로 빠진 그룹 1" in pg.inner_text("#main-alerts").replace("\n", " "), "MAIN: alert strip reports the dropped group")
        shot(pg, "main-alert")
        pg.click("#alerts-go"); pg.wait_for_selector("#sub-groups:visible")
        check(pg.locator("#sub-groups").is_visible(), "MAIN: the alert strip jumps to 관리 › 그룹")
        pg.wait_for_selector("#gd-proxy")
        check(pg.locator("#gd-proxy option").count() == 2, "프록시 교체: offers the unused proxies only")
        pg.click('#group-detail [data-act="replace_proxy"]'); pg.wait_for_selector("#group-detail:has-text('9.9.9.3:82')")
        pg.wait_for_selector(".gc.dead", state="detached")
        check("가동" in pg.inner_text("#group-detail"), "프록시 교체: the group runs again with the new proxy")
        # account ban -> drop, delete banned, fill
        # account ban -> ban chain: the group is held (attention tab), its proxy quarantined for 7 days
        dialogs.clear(); pg.click('#group-detail [data-act="ban"][data-login="user1@mail.com"]'); pg.wait_for_selector("#group-detail:has-text('멈춤 (밴 관리')")
        check(len(dialogs) == 1 and "7일 격리" in dialogs[0], "계정 밴: the confirm says what will happen (held, proxy quarantined)")
        pg.wait_for_selector("#nav-attention:text-is('1')"); pg.wait_for_selector("#nav-attention2:text-is('1')"); check(True, "PROFILE and its 밴 관리 tab show how many groups are held")
        pg.click('#group-detail [data-act="to_attention"]'); pg.wait_for_selector("#att-groups .att-g")
        check(pg.locator("#sub-attention").is_visible() and pg.locator("#sub-groups").is_hidden() and pg.locator('[data-sub="attention"].sel').count() == 1, "밴 관리 is an inner tab of PROFILE")
        a = pg.inner_text("#att-groups")
        check("그룹 1-1" in a and "user1@mail.com" in a and "밴 아님 · 주의" in a and "격리" in a, "주의: the held group lists its accounts (banned / not banned) and the quarantined proxy")
        held = api("/api/fleet/state?v=attention")["attention"]["groups"][0]["proxy"]
        check(held in pg.inner_text("#att-quar") and "남음" in pg.inner_text("#att-quar"), "주의: the group's proxy is listed in the 7-day quarantine")
        st = api("/api/fleet/state?v=manage")
        check(st["proxies"]["quarantine"] == 1 and st["proxies"]["free"] == 1, "격리 프록시 is not offered as unused")
        shot(pg, "attention")
        pg.click('#att-groups [data-att="unhold"]'); pg.wait_for_selector("#att-msg:has-text('아직 못 돌아요')", timeout=6000)
        check(api("/api/fleet/state?v=attention")["attention"]["groups"] == [], "주의 › 재개: the hold is lifted (a banned account still keeps the group out)")
        pg.click('#att-quar [data-att="release"]'); pg.wait_for_selector("#att-quar:has-text('격리 중인 프록시가 없어요')", timeout=6000)
        check(True, "주의 › 격리 해제: the admin can end the quarantine early")
        pg.fill("#att-hook", "https://example.com/not-discord"); pg.click("#att-hook-save"); pg.wait_for_selector("#att-hook-msg:has-text('하지 못했어요')", timeout=6000)
        check(True, "웹훅: anything but a Discord webhook URL is refused")
        pg.fill("#att-hook", HOOK); pg.click("#att-hook-save"); pg.wait_for_selector("#att-hook-msg:has-text('저장했어요')", timeout=6000)
        pg.wait_for_selector("#att-hook-state:has-text('설정됨')")
        check(pg.input_value("#att-hook") == "" and "webhooks" not in pg.inner_text("#sub-attention"), "웹훅: saved, field emptied, the address is not shown again")
        hook_back = "".join(json.dumps(api(f"/api/fleet/state?v={v}")) for v in ("main", "manage", "attention", "all")) + json.dumps(api("/api/fleet/export")) + json.dumps(api("/api/farm/state"))
        check(api("/api/fleet/state?v=attention")["attention"]["webhook"]["set"] is True and "z" * 30 not in hook_back and "webhooks/" not in hook_back, "웹훅: state says 'set' only, the address never comes back out")
        pg.click("#att-hook-clear"); pg.wait_for_selector("#att-hook-state:has-text('설정 안 됨')", timeout=6000)      # (so nothing below is ever sent anywhere)
        check(api("/api/fleet/state?v=attention")["attention"]["webhook"]["set"] is False, "웹훅: 삭제 removes it")
        pg.click('#view-profile [data-sub="groups"]'); pg.wait_for_selector("#group-detail:has-text('밴으로 빠짐')")
        shot(pg, "manage-groups-banned")
        pg.click('#group-detail [data-act="delete_bad"]'); pg.wait_for_selector("#group-detail:has-text('계정 부족')")
        check("user1@mail.com" not in pg.inner_text("#group-detail"), "밴 계정 삭제: the banned account is gone")
        pg.click('#group-detail [data-act="fill"]'); pg.wait_for_selector("#group-detail:has-text('user6@mail.com')")
        pg.wait_for_selector("#group-detail:has-text('가동')")
        check(True, "빈자리 채우기: the unplaced account took the empty seat")
        pg.click('#group-detail [data-act="release"]'); pg.wait_for_selector("#group-detail", state="hidden")
        check([c.inner_text() for c in pg.locator(".gc").all()] == ["2-1"], "이 그룹 해제: released")
        pg.wait_for_selector("#undo-go"); pg.click("#undo-go"); pg.wait_for_selector('.gc >> text="1-1"')
        check(len(pg.locator(".gc").all()) == 2, "되돌리기: the released group is back")
        with pg.expect_download() as dl: pg.click("#layout-export")
        lay = open(dl.value.path(), encoding="utf-8").read()
        check(set(json.loads(lay)) == {"v", "exportedAt", "accounts", "accountBad", "proxies", "proxyBad", "groups"} and not any(x in lay for x in SECRETS), "배치 내보내기: ids and host:port only")
        pg.locator("#audit-box summary").click(); pg.wait_for_selector("#audit-log:has-text('프록시 교체')")
        check("그룹 만들기" in pg.inner_text("#audit-log"), "변경 기록 lists the changes")

        # ---- cleanup with confirm + undo ----
        pg.click('button[data-sub="accounts"]'); pg.fill("#raw", line(20) + "\n" + line(21)); pg.click("#fleet-import"); pg.wait_for_selector("#fleet-import-msg:has-text('총 8')")
        dialogs.clear(); pg.click('#acct-clean [data-clean="unplaced"]'); pg.wait_for_selector("#acct-clean-msg:has-text('2개를 지웠어요')")
        check(len(dialogs) == 1 and "미배치 계정 2개" in dialogs[0], "정리: confirm dialog names the exact count")
        pg.wait_for_selector("#acct-tiles .tile:first-child b:text-is('6')"); check(True, "정리: unplaced accounts deleted")
        pg.fill("#raw", "\n".join(line(i) for i in (0, 2, 3, 4, 5))); pg.click('#acct-clean [data-clean="not_in"]'); pg.wait_for_selector("#acct-clean-msg:has-text('1개를 지웠어요')")
        check("그룹 1개" in dialogs[-1], "정리: deleting a grouped account warns about the affected group")
        pg.click("#undo-go"); pg.wait_for_selector("#acct-tiles .tile:first-child b:text-is('6')")
        pg.fill("#raw", ""); pg.click('#acct-clean [data-clean="unlinked"]'); pg.wait_for_selector("#acct-clean-msg:has-text('Violet이 아직')")
        check(api("/api/fleet/state?v=manage")["accounts"]["total"] == 6, "정리: 'not found in Violet' refuses before Violet has reported")
        pg.fill("#acct-find", line(2).split("|")[0].split(":")[0][:6]); pg.wait_for_selector("#acct-found .found-row")
        n0 = pg.locator("#acct-found .found-row").count()
        dialogs.clear(); pg.locator("#acct-found .found-row button").first.click(); pg.wait_for_selector("#acct-clean-msg:has-text('1개를 지웠어요')")
        check(len(dialogs) == 1 and "선택한 계정 1개" in dialogs[0], "검색 삭제: one search hit deleted after a confirm")
        pg.click("#undo-go"); pg.fill("#acct-find", "")
        shot(pg, "manage-accounts")
        pg.click('button[data-sub="proxies"]'); pg.fill("#proxy-raw", "9.9.9.4:83:proxyuser:proxypass"); pg.click("#proxy-ban"); pg.wait_for_selector("#pool-msg:has-text('1개 밴 표시')")
        pg.click('#proxy-clean [data-clean="bad"]'); pg.wait_for_selector("#proxy-clean-msg:has-text('2개를 지웠어요')")
        pg.wait_for_selector("#proxy-tiles .tile:first-child b:text-is('2')"); check(True, "프록시 정리: banned proxies deleted")
        shot(pg, "manage-proxies")

        # ---- MAIN / PART with a Violet client connected ----
        api("/api/fleet/hello", {"pc": 1, "current": 100, "profiles": [{"id": 100 + i, "name": f"user{i}@mail.com", "running": False} for i in range(7)], "proxies": [], "classes": ["Hero"], "stage": "FIELD"})
        pg.click('button[data-view="main"]')
        pg.wait_for_selector("#main-rail .cell")
        pg.wait_for_selector("#main-rail:has-text('/ 1 켜짐')")
        rail = [c.inner_text().split("\n")[0] for c in pg.locator("#main-rail .cell").all()]
        check(rail == ["타워", "워커", "컴퓨터", "세션"], f"MAIN: the status rail is tower / workers / computers / sessions ({rail})")
        pg.wait_for_selector("#main-prog .runs")
        prog = pg.inner_text("#main-prog").replace("\n", " ")
        check("진척도" in prog and "계정 6개" in prog and all(k in prog for k in ("NEW", "WAIT", "READY", "COMPLETE", "New run", "Ready waiting", "21 run")) and pg.locator("#main-prog .key.em").count() == 2, "MAIN: progress shows the States (WAIT and READY large) and the Runs playing now")
        pg.wait_for_selector("#main-grid .gt")
        check(pg.locator("#main-grid .gt").count() == 2 and pg.locator("#main-grid .gt .gb i").count() == 6, "MAIN › 그룹 한눈에: one tile per group, one bar per account")
        pg.click('#grid-filter [data-gf="problem"]'); pg.wait_for_selector("#grid-head:has-text('/ 2')")
        bad_n = pg.locator("#main-grid .gt").count()
        pg.click('#grid-filter [data-gf="all"]')
        pg.locator("#main-grid .gt").first.click(); pg.wait_for_selector("#sub-groups:visible"); pg.wait_for_selector("#group-detail:not([hidden])")
        check(True, f"그룹 한눈에: the problem filter works ({bad_n} shown) and a tile opens the group in PROFILE › 그룹")
        pg.click('button[data-view="main"]'); pg.wait_for_selector("#main-rail .cell")
        check(pg.locator("#main-pcs .pc-card").count() == 1 and pg.locator("#main-pcs .sq").count() == 2, "MAIN: 1 PC card with 2 session squares")
        check(pg.locator("#view-main .panel").count() == 3 and pg.locator("#pf-list .pf-row").count() >= 8 and pg.locator("#view-main #gather-box, #view-main #lv-list, #view-main #farm-settings, #view-main .farm-card").count() == 0,
              "MAIN: 시작 전 점검 + nothing else (no gather, lists, settings or per-account cards)")
        check("컴퓨터 1대 중 1대 켜짐" in pg.inner_text("#page-sub"), "MAIN: the line under the title says how many computers and workers are on")
        shot(pg, "main")
        pg.click('.tab[data-view="sched"]'); pg.click('[data-sub="progress"]')
        check(pg.locator("#lv-list").is_visible() and pg.locator("#soon-list").is_visible() and pg.locator("#farm-log div").count() >= 1, "스케줄 › 진행: leveling / soon-READY / event log")
        pg.click('[data-sub="settings"]'); pg.wait_for_selector("#fs-target")
        check([j.get_attribute("data-class") for j in pg.locator("#fs-classes .job").all()] == ["전사", "씨프", "어쌔신", "궁수"] and "Hero" not in pg.inner_text("#farm-settings"),
              "설정: the jobs are Classic World's four (not the class list Violet's panel reports)")
        pg.fill("#fs-target", "20"); pg.uncheck('#fs-classes .job[data-class="씨프"] .fs-on'); pg.click("#fs-save")
        pg.wait_for_selector("#lv-head:has-text('목표 Lv20')", state="attached")
        fs = api("/api/farm/state")["settings"]
        check((fs["targetLevel"], fs["excluded"], fs["profileMap"]) == (20, ["씨프"], {}), "설정: save reaches the server (target level, a job taken out of the random pool)")
        pg.wait_for_selector('#fs-classes .job.off[data-class="씨프"]'); pg.check('#fs-classes .job[data-class="씨프"] .fs-on')
        pg.fill('#fs-classes .job[data-class="궁수"] .fs-cp', "생성 DEX"); pg.click("#fs-save")
        pg.wait_for_selector("#fs-msg:has-text('저장했어요')")
        fs = api("/api/farm/state")["settings"]
        check(fs["createMap"] == {"궁수": "생성 DEX"} and fs["profileMap"] == {} and pg.input_value('#fs-classes .job[data-class="궁수"] .fs-cp') == "생성 DEX"
              and pg.get_attribute('#fs-classes .job[data-class="전사"] .fs-cp', "placeholder") == "생성-전사",
              "설정: creation profile per job is saved (empty = 생성-<job>), leveling profile stays the job's name")
        shot(pg, "sched-settings")
        names = os.path.join(tempfile.mkdtemp(), "names.csv")
        open(names, "w", encoding="utf-8").write("name,category,length\nBaddauv,monster,7\nBaedra,monster,6\nbaedra,npc,6\nx!,item,2\n")
        pg.set_input_files("#names-file", names); pg.click("#names-add")
        pg.wait_for_selector("#names-msg:has-text('추가했어요')"); pg.wait_for_selector("#names-head:has-text('남은 이름 2개')")
        check("2개" in pg.inner_text("#names-msg") and pg.locator("#names-head:has-text('남은 이름 2개')").count() == 1
              and "Baddauv" in pg.inner_text("#names-counts") and "pool" not in api("/api/farm/state")["names"],
              "이름 목록: a CSV is added (header, a duplicate and a bad name left out), the count shows; the list itself is never sent out")
        pg.click('[data-sub="timeline"]'); pg.wait_for_selector(".tl-row")
        check(pg.locator(".tl-row").count() == 2, "스케줄: 2 session bars")
        check(pg.locator(".tl-bar .tl-segs > div").count() >= 6, "스케줄: 3+ colored segments per bar")
        check(pg.locator("#sub-timeline table").count() == 0, "스케줄: no table")
        pg.locator(".tl-row").first.click(); pg.wait_for_selector(".part-d")
        check("교대 1" in pg.inner_text("#part-detail") and "@mail.com" in pg.inner_text("#part-detail"), "스케줄: row click shows the session's 3 accounts")
        pg.click('#part-detail button[data-fast="on"]')
        pg.wait_for_selector("#part-detail :text('시험 교대 중')", timeout=8000)
        check("10분씩" in pg.inner_text("#part-detail") and "이 세션만 켬" in pg.inner_text("#part-detail"), "스케줄: 시험 교대 starts on the chosen seat (10 min blocks, this seat only)")
        pg.click('#part-detail button[data-fast="off"]')
        pg.wait_for_selector('#part-detail button[data-fast="on"]', timeout=8000)
        check(True, "스케줄: 시험 교대 off again")
        shot(pg, "part")

        # ---- light polling: unchanged views answer 304 and the DOM is left alone ----
        pg.click('button[data-view="main"]'); pg.wait_for_selector("#main-rail .cell"); pg.wait_for_timeout(1500)
        pg.evaluate("window.__m = 0; new MutationObserver((l) => { window.__m += l.length; }).observe(document.getElementById('main-pcs'), {childList: true, subtree: true, attributes: true, characterData: true})")
        statuses.clear(); pg.wait_for_timeout(11500)
        check(len(statuses) >= 2 and all(s == 304 for s in statuses), f"idle polls are 304 Not Modified {statuses}")
        check(pg.evaluate("window.__m") == 0, "idle polls do not touch the PC cards")
        # ---- slow / unreachable server: the last data stays on screen ----
        pg.route("**/api/fleet/state*", lambda r: r.abort())
        pg.wait_for_selector("#fleet-conn:has-text('서버 응답이 늦어요')", timeout=15000)
        check(pg.locator("#main-pcs .pc-card").count() == 1 and "/ 1 켜짐" in pg.inner_text("#main-rail"), "server down: the page keeps showing the last data")
        pg.unroute("**/api/fleet/state*")
        pg.wait_for_selector("#fleet-conn:has-text('live')", timeout=25000); check(True, "server back: polling recovers by itself")

        # ---- manual halt button, agent state, site-only running state, auto refill switch ----
        check("에이전트 미연결" in pg.inner_text("#agent-state"), "MAIN: agent state is shown (never connected)")
        api("/api/fleet/web", {"ask": True})
        pg.wait_for_selector("#agent-state:has-text('에이전트 연결됨')", timeout=8000); check(True, "MAIN: agent state follows the agent's calls")
        n = len(dialogs); pg.click("#main-halt")
        pg.wait_for_selector("#main-alerts:has-text('전체 정지 중')", timeout=8000)
        check(len(dialogs) == n + 1 and "전체 정지할까요" in dialogs[-1], "MAIN: 전체 정지 asks first")
        check(api("/api/fleet/state?v=main")["halt"]["on"] and pg.locator("#main-halt").is_hidden(), "MAIN: manual halt stops the fleet and shows the banner")
        pg.click("#halt-resume"); pg.wait_for_selector("#main-alerts:has-text('전체 정지 중')", state="detached", timeout=8000)
        check(not api("/api/fleet/state?v=main")["halt"]["on"] and pg.locator("#main-halt").is_visible(), "MAIN: resume brings the button back")
        pg.click('.tab[data-view="profile"]'); pg.click('[data-sub="proxy"]')
        check(pg.locator("#sub-proxy").is_visible() and pg.locator("#run").is_visible() and pg.locator("#view-main").is_hidden(), "PROFILE › 프록시 검사: opens with the check form")
        pg.click('button[data-view="main"]')
        pg.click('.tab[data-view="profile"]'); pg.click('button[data-sub="groups"]')
        pg.check("#group-auto"); pg.wait_for_selector("#group-msg:has-text('자동 보충을 켰어요')", timeout=6000)
        check(api("/api/fleet/state?v=manage")["autoRefill"] is True, "그룹: 자동 보충 switch reaches the server")
        pg.uncheck("#group-auto"); pg.wait_for_selector("#group-msg:has-text('자동 보충을 껐어요')", timeout=6000)
        check(api("/api/fleet/state?v=manage")["autoRefill"] is False, "그룹: 자동 보충 can be switched off again")
        pg.click('button[data-view="main"]')

        # ---- 관리 › 기존 프로필: the Violet profiles that already exist (rename / proxy / settings profile through the tower) ----
        VP = [{"id": 100 + i, "name": f"user{i}@mail.com", "running": False, "game": "classic"} for i in range(7)] + \
             [{"id": 301 + i, "name": f"legacy {i + 1}", "running": i == 3, "game": "classic", "proxyId": 71 if i == 0 else None, "settingsId": 7 if i == 0 else None} for i in range(4)] + \
             [{"id": 305, "name": "le***@mail.com", "running": False, "game": "classic"}, {"id": 400, "name": "gms profile", "running": False, "game": "gms"}]
        VX = [{"id": 71, "name": "px one", "ip": "7.7.7.1", "port": 1080}, {"id": 72, "name": "px two", "ip": "7.7.7.2", "port": 1080}, {"id": 79, "name": "violet px", "ip": "7.7.7.9", "port": 1080, "managed": True}]
        VS = [{"id": 7, "name": "Classic base"}, {"id": 8, "name": "Hero"}]
        def tower(report=None):               # the tower's controller: a hello with the current lists, or one report; returns the `update` ops it got
            body = report or {"pc": 1, "current": 100, "profiles": VP, "proxies": VX, "settingsList": VS, "settingsProfiles": [x["name"] for x in VS], "classes": ["Hero"], "stage": "FIELD"}
            return [o for o in api("/api/fleet/" + ("report" if report else "hello"), dict(body, ctl=2))["ops"] if o["op"] == "update"]
        def tower_run(fail=None):             # carry out every pending op like Violet would, answer, then send the fresh list
            done = []
            for _ in range(12):
                ops = tower({"pc": 1, "event": "heartbeat", "account": 100})
                for o in ops:
                    pr = next(x for x in VP if x["id"] == o["profile"]); err = (fail or {}).get(o["profile"])
                    if not err:
                        if "name" in o: pr["name"] = o["name"] or o.get("after") or pr["name"]
                        if "proxyId" in o: pr["proxyId"] = o["proxyId"] or None
                        if "settingsId" in o: pr["settingsId"] = o["settingsId"] or None
                    tower({"pc": 1, "event": "op_result", "op": "update", "id": o["id"], "profile": o["profile"], "ok": not err, "error": err, "account": 100})
                    done.append(o)
                if not ops and done: break
                time.sleep(1.2)
            time.sleep(3.2); tower()
            return done
        tower()
        pg.click('.tab[data-view="profile"]'); pg.click('button[data-sub="profiles"]'); pg.wait_for_selector("#pm-rows tr")
        check(pg.locator("#pg-go").is_visible() and pg.locator("#pg-pick").is_visible(), "기존 프로필: the make-groups-from-these-profiles panel is there")
        check(pg.locator("#sub-profiles").is_visible() and pg.locator("#sub-groups").is_hidden(), "기존 프로필: its own sub-panel under 관리")
        pg.click('button[data-sub="accounts"]')
        pg.fill("#cut-raw", "\n".join(f"u{i}@x.com:pw{i}" for i in range(20)) + "\nu3@x.com:zz")
        pg.fill("#cut-target", "8"); pg.fill("#cut-top", "5")
        check(pg.input_value("#cut-bot") == "3" and "중복 ID 1" in pg.inner_text("#cut-head") and "남는 줄 13" in pg.inner_text("#cut-msg"),
              "목록 나누기: top 5 makes bottom 3 for a target of 8, duplicates and the rest are counted")
        pg.click("#cut-use")
        got = pg.input_value("#raw").split("\n")
        check(len(got) == 8 and got[0].startswith("u0@") and got[4].startswith("u4@") and got[5].startswith("u18@") and got[7] == "u3@x.com:zz", "목록 나누기: the first 5 and the last 3 lines land in the paste box")
        with pg.expect_download() as d1:
            pg.click("#cut-dl")
        dl1 = d1.value
        txt1 = open(dl1.path(), encoding="utf-8").read().splitlines()
        check(dl1.suggested_filename == "고른것-8줄.txt" and len(txt1) == 8 and txt1[0].startswith("u0@") and txt1[7] == "u3@x.com:zz", "목록 나누기: TXT download of the picked lines")
        pg.fill("#raw", ""); pg.fill("#cut-raw", "")
        pg.click('button[data-sub="profiles"]')
        n_hidden = pg.locator("#pm-rows tr").count()
        pg.check("#pm-showg"); time.sleep(0.3)
        check(n_hidden <= pg.locator("#pm-rows tr").count(), "기존 프로필: grouped profiles are hidden until asked for")
        check(pg.locator("#pm-rows tr").count() == 12 and "gms profile" not in pg.inner_text("#pm-rows") and "GMS" in pg.inner_text("#pm-head"), "기존 프로필: every Classic profile is listed, the GMS one is not")
        row = lambda pid: pg.locator(f'#pm-rows tr[data-id="{pid}"]')
        check("7.7.7.1:1080" in row(301).inner_text() and "Classic base" in row(301).inner_text() and "켜짐" in row(304).inner_text() and "이름 없음" in row(305).inner_text() and "없음" in row(302).inner_text(),
              "기존 프로필: name (masked e-mail when unnamed), proxy host:port, settings profile, running")
        check("그룹 " in row(102).inner_text() and pg.locator("#pm-form input[type=password]").count() == 0 and pg.locator('#sub-profiles .hint[title*="비밀번호는 Violet이 알려 주지 않아서"]').count() == 1, "기존 프로필: group members are marked; no password field anywhere")
        check(pg.locator("#pm-apply").is_disabled(), "기존 프로필: nothing can be applied before a preview")
        for pid in (301, 302, 303, 304): row(pid).locator(".pm-cb").check()
        pg.wait_for_selector("#pm-sel:has-text('4개 선택')"); check("켜져 있는 1개" in pg.inner_text("#pm-sel"), "기존 프로필: the selection says how many of it are running")
        pg.check("#pm-do-name"); pg.fill("#pm-pattern", "fixed"); pg.click("#pm-preview"); pg.wait_for_selector("#pm-errors")
        check("{n}" in pg.inner_text("#pm-errors") and pg.locator("#pm-apply").is_disabled(), "이름 패턴: without {n} several profiles would get one name -> refused, apply stays off")
        pg.fill("#pm-pattern", "user0@mail.com {n}"); pg.fill("#pm-pattern", "legacy {n}"); pg.fill("#pm-start", "2"); pg.click("#pm-preview"); pg.wait_for_selector("#pm-errors")
        check("이미 쓰는 이름" in pg.inner_text("#pm-errors"), "이름: a name another profile already uses is refused in the preview")
        pg.fill("#pm-pattern", "CW-{n}"); pg.fill("#pm-start", "1"); pg.fill("#pm-pad", "2")
        pg.check("#pm-do-proxy"); pg.wait_for_selector("#pm-px-warn:visible")
        check("7일 격리" in pg.inner_text("#pm-px-warn") and "모두 멈춰요" in pg.inner_text("#pm-px-warn"), "프록시: the one-ban-stops-all warning is shown")
        check(pg.locator('#pm-proxy-one option[value="79"]').is_disabled() and "Violet 프록시" in pg.locator('#pm-proxy-one option[value="79"]').inner_text(), "프록시: a managed (Violet) proxy is marked and cannot be chosen")
        pg.select_option("#pm-proxy-mode", "share"); pg.wait_for_selector("#pm-px label"); pg.fill("#pm-per", "3")
        check(pg.locator('#pm-px input[data-px="79"]').is_disabled() and pg.locator("#pm-px label").count() == 3, "프록시 나눠 쓰기: lists the tower's proxies, the managed one is off")
        pg.locator('#pm-px input[data-px="71"]').check(); pg.click("#pm-preview"); pg.wait_for_selector("#pm-errors:has-text('프록시가 모자라요')")
        check(True, "프록시 나눠 쓰기: too few proxies for the selection is refused with the numbers")
        pg.locator('#pm-px input[data-px="72"]').check()
        pg.check("#pm-do-set"); pg.select_option("#pm-set", "8")
        pg.click("#pm-preview"); pg.wait_for_selector("#pm-plan:has-text('적용 3')")
        plan = pg.inner_text("#pm-plan")
        check("건너뜀 1" in plan and "CW-01" in plan and "CW-03" in plan and "7.7.7.2:1080" in plan and "Hero" in plan and "running" in plan and pg.locator("#pm-errors").count() == 0,
              "미리보기: names CW-01.., the proxy per 3, the settings profile, and the running profile as skipped")
        check(pg.locator("#pm-apply").is_enabled(), "미리보기 뒤에만 적용 버튼이 켜져요")
        pg.fill("#pm-start", "5"); check(pg.locator("#pm-apply").is_disabled(), "the form changed after the preview: apply is off again")
        pg.fill("#pm-start", "1"); pg.click("#pm-preview"); pg.wait_for_selector("#pm-apply:not([disabled])")
        dialogs.clear(); pg.click("#pm-apply"); pg.wait_for_selector("#pm-msg:has-text('요청 3개')", timeout=6000)
        check(len(dialogs) == 1 and "프로필 3개" in dialogs[0] and "건너뛰는 프로필 1개" in dialogs[0], "적용: the confirm names the counts")
        pg.wait_for_selector("#pm-rows:has-text('대기')"); check("건너뜀" in row(304).inner_text() and "running" in row(304).inner_text(), "적용: queued rows wait, the running profile shows 'skipped: running'")
        ops = tower_run()
        check(sorted((o["profile"], o.get("name"), o.get("proxyId"), o.get("settingsId")) for o in ops) == [(301, "CW-01", None, 8), (302, "CW-02", 71, 8), (303, "CW-03", 71, 8)],
              f"타워가 받은 op: only the changed fields, by profile id ({len(ops)})")
        pg.wait_for_selector('#pm-rows tr[data-id="303"]:has-text("완료")', timeout=15000)
        check("CW-02" in row(302).inner_text() and "7.7.7.1:1080" in row(302).inner_text() and "Hero" in row(302).inner_text() and "완료 3" in pg.inner_text("#pm-tally"), "결과: rows turn 'done' once the tower's next list shows the change")
        shot(pg, "manage-profiles")
        # the running game closes -> retry
        VP[10]["running"] = False; tower(); pg.wait_for_selector('#pm-rows tr[data-id="304"]:has-text("꺼짐")', timeout=15000)
        pg.click("#pm-retry"); pg.wait_for_selector("#pm-job-msg:has-text('다시 요청 1개')", timeout=6000)
        ops = tower_run({304: "managed_proxy"})
        pg.wait_for_selector('#pm-rows tr[data-id="304"]:has-text("managed_proxy")', timeout=15000)
        check(ops[0].get("name") == "CW-04" and ops[0].get("proxyId") == 72 and "Violet 프록시는" in row(304).inner_text() and "실패" in row(304).inner_text(), "다시 시도: the skipped profile keeps its planned values; Violet's error code is shown with an explanation")
        # per-row edit of a group member's profile: the dashboard link follows the new name
        pg.click("#pm-clear"); pg.wait_for_selector("#pm-job-msg:has-text('지웠어요')", timeout=6000)
        pg.uncheck("#pm-all") if pg.locator("#pm-all").is_checked() else None
        for pid in (301, 302, 303, 304): row(pid).locator(".pm-cb").uncheck()
        pg.uncheck("#pm-do-proxy"); pg.uncheck("#pm-do-set")
        row(103).locator(".pm-in").fill("Main 3")
        check(row(103).locator(".pm-cb").is_checked() and pg.input_value("#pm-name-mode") == "each" and "1개 선택" in pg.inner_text("#pm-sel"), "직접 입력: typing a new name selects the row and switches to per-row names")
        pg.click("#pm-preview"); pg.wait_for_selector("#pm-plan:has-text('연결도 새 이름으로')")
        pg.click("#pm-apply"); pg.wait_for_selector("#pm-msg:has-text('요청 1개')", timeout=6000)
        tower_run(); pg.wait_for_selector('#pm-rows tr[data-id="103"]:has-text("완료")', timeout=15000)
        ex = api("/api/fleet/export")
        gst = api("/api/fleet/state?v=manage")
        check("Main 3" in row(103).inner_text() and "user3@mail.com" in ex["accounts"] and gst["accounts"]["linked"] >= 6, "그룹 계정의 프로필 이름을 바꿔도 계정 연결(Violet 프로필 연결 수)은 그대로")
        # undo
        check(pg.locator("#pm-undo").is_enabled() and "4개" in pg.inner_text("#pm-undo"), "되돌리기: counts the profiles changed in this session")
        dialogs.clear(); pg.click("#pm-undo"); pg.wait_for_selector("#pm-job-msg:has-text('되돌리기 요청 4개')", timeout=6000)
        tower_run(); pg.wait_for_selector('#pm-rows tr[data-id="103"]:has-text("user3@mail.com")', timeout=15000)
        pg.wait_for_selector('#pm-rows tr[data-id="301"]:has-text("legacy 1")', timeout=15000)
        check(len(dialogs) == 1 and [x["name"] for x in VP[7:10]] == ["legacy 1", "legacy 2", "legacy 3"] and VP[7].get("proxyId") == 71 and VP[8].get("proxyId") is None and VP[7].get("settingsId") == 7 and VP[3]["name"] == "user3@mail.com",
              "되돌리기: old names, proxies and settings profiles are back in (the fake) Violet")
        pm_back = json.dumps(api("/api/fleet/state?v=profiles"))
        check(not any(x in pm_back for x in SECRETS) and '"email"' not in pm_back and '"password"' not in pm_back, "기존 프로필 view: no password / e-mail field in it")
        pg.click('button[data-sub="accounts"]'); pg.click('.tab[data-view="meso"]'); pg.click('[data-sub="move"]')

        # ---- MESO › 이전 › 집결: channel + map id form, start / release, "지금 위치" table ----
        pg.wait_for_selector("#gather-box"); pg.wait_for_selector("#where-list .fkv")
        check(pg.input_value("#gather-ch") == "38" and pg.input_value("#gather-map") == "" and pg.locator("#gather-start").is_disabled() and pg.locator("#gather-stop").is_disabled()
              and "꺼짐" in pg.inner_text("#gather-head"), "집결: channel defaults to 38, map id is empty, start is disabled until both are valid")
        pg.fill("#gather-map", "0"); check(pg.locator("#gather-start").is_disabled(), "집결: map id 0 keeps the button disabled")
        pg.fill("#gather-map", "123456789"); pg.fill("#gather-ch", "999"); check(pg.locator("#gather-start").is_disabled(), "집결: channel 999 keeps the button disabled")
        for bad in ({"channel": 0, "map": 5}, {"channel": 38, "map": "니오라호텔"}, {"channel": 38}):
            check("error" in api("/api/fleet/gather", {"action": "start", **bad}), f"집결: the server refuses {bad} too")
        pg.fill("#gather-ch", "38"); pg.fill("#gather-label", "커닝시티 니오라호텔"); check(pg.locator("#gather-start").is_enabled(), "집결: valid channel + map id enable the button")
        api("/api/fleet/report", {"pc": 1, "event": "heartbeat", "account": 100, "stage": "FIELD", "level": 3, "charName": "Kim<b>", "ctl": 3, "ch": 7, "map": 104000000, "mapName": "Lith Harbor"})
        pg.wait_for_selector("#where-list tr:has-text('104000000')", timeout=8000)
        w = pg.inner_text("#where-list")
        check("user0@mail.com" in w and "Lith Harbor" in w and "Kim<b>" in w and "7" in w and pg.locator("#where-list b >> text=Kim").count() == 0, "지금 위치: account, character, channel, map id and map name of a reporting game (text is escaped)")
        dialogs.clear(); pg.click("#gather-start"); pg.wait_for_selector("#gather-head:has-text('집결 중')", timeout=6000)
        gv = api("/api/fleet/state?v=main")["gather"]
        check(len(dialogs) == 1 and "채널 38" in dialogs[0] and (gv["on"], gv["channel"], gv["map"], gv["label"]) == (True, 38, 123456789, "커닝시티 니오라호텔"), "집결 시작: asks once, then the target is on in the fleet state")
        check("채널 38" in pg.inner_text("#gather-status").replace("\n", " ") and "123456789" in pg.inner_text("#gather-status") and "도착" in pg.inner_text("#gather-head") and pg.locator("#gather-stop").is_enabled(), "집결 중: target and arrived / total are shown, release is enabled")
        check(pg.locator("#where-list th >> text=집결").count() == 1, "집결 중: the table gets a per-game status column")
        shot(pg, "main-gather-on")
        pg.click("#gather-stop"); pg.wait_for_selector("#gather-head:has-text('꺼짐')", timeout=6000)
        gv = api("/api/fleet/state?v=main")["gather"]
        check(gv["on"] is False and gv["map"] == 123456789 and pg.input_value("#gather-map") == "123456789" and pg.locator("#gather-stop").is_disabled(), "집결 해제: off, the form keeps the last target")

        # ---- 집결 › 타워 따라가기 + 드롭 이전 ----
        check("타워 위치를 아직 못 받았어요" in pg.inner_text("#tower-pos") and pg.locator("#xf-start").is_disabled() and pg.locator("#xf-stop").is_disabled(), "타워 따라가기: no tower position yet is said plainly, a drop transfer cannot start")
        pg.fill("#gather-map", ""); pg.check("#gather-follow")
        check(pg.locator("#gather-map").is_disabled() and pg.locator("#gather-ch").is_disabled() and pg.locator("#gather-start").is_enabled(), "타워 따라가기: the channel / map inputs are off and start is enabled without a map id")
        api("/api/fleet/report", {"pc": 1, "event": "heartbeat", "account": 999, "stage": "FIELD", "charName": "TowerChar", "ctl": 9, "role": "tower", "ch": 38, "map": 103000000, "mapName": "Kerning City", "x": 512, "y": 88})
        pg.wait_for_selector("#tower-pos:has-text('TowerChar')", timeout=8000)
        check("103000000" in pg.inner_text("#tower-pos") and "Kerning City" in pg.inner_text("#tower-pos"), "타워 위치: channel, map id, map name and character are shown")
        WK = {"pc": 1, "event": "heartbeat", "account": 100, "stage": "FIELD", "level": 3, "charName": "Kim", "ctl": 9, "ch": 38, "map": 103000000, "mapName": "Kerning City", "x": 400, "y": 88}
        api("/api/fleet/report", WK)
        pg.wait_for_selector("#xf-aid option:not([value=''])", state="attached", timeout=8000)
        check("user0@mail.com" in pg.inner_text("#xf-aid") and pg.locator("#xf-start").is_enabled(), "드롭 이전: a worker on the tower's map is offered and start is enabled")
        dialogs.clear(); pg.click("#gather-start"); pg.wait_for_selector("#gather-head:has-text('타워 따라가기')", timeout=6000)
        gv = api("/api/fleet/state?v=main")["gather"]
        check(len(dialogs) == 1 and "타워" in dialogs[0] and (gv["on"], gv["follow"], gv["channel"], gv["map"]) == (True, True, 38, 103000000), "타워 따라가기 시작: the target is the tower's channel + map")
        pg.click("#gather-stop"); pg.wait_for_selector("#gather-head:has-text('꺼짐')", timeout=6000)
        check("error" in api("/api/fleet/xfer", {"action": "start", "aid": "100", "items": [], "meso": True}), "드롭 이전: the server refuses a meso-only transfer (meso cannot be dropped)")
        pg.click("#xf-start"); pg.wait_for_selector("#xf-msg:has-text('숫자로')")
        pg.fill("#xf-items", "4000000, 4000016"); dialogs.clear(); pg.click("#xf-start"); pg.wait_for_selector("#xf-head:has-text('진행 중')", timeout=6000)
        xv = api("/api/fleet/state?v=main")["gather"]["xfer"]
        check(len(dialogs) == 1 and "4000000, 4000016" in dialogs[0] and "메소" not in dialogs[0] and xv["on"] and xv["items"] == [4000000, 4000016] and "meso" not in xv and "tradetest" not in api("/api/fleet/state?v=main")["gather"],
              "드롭 이전 시작: asks once, items only, the transfer is on (no meso field, no trade test in the state)")
        api("/api/fleet/report", dict(WK, xfer={"id": xv["t"], "st": "done", "n": 150, "drops": 2}))
        pg.wait_for_selector("#xf-result:has-text('끝')", timeout=8000)
        r = pg.inner_text("#xf-result")
        check("150" in r and "메소" not in r and pg.locator("#xf-start").is_enabled() and pg.locator("#nav-move").inner_text() == "", "드롭 이전 끝: the count is shown, nothing about meso")
        check(pg.locator("#xf-batch").is_enabled(), "일괄 이전: the button is there and enabled with a worker on the tower's map")
        api("/api/fleet/items", {"action": "watch", "ids": [4000000]})
        dialogs.clear(); pg.click("#xf-batch"); pg.wait_for_selector("#xf-batch-st .xb", timeout=6000)
        check(len(dialogs) == 1 and "1명" in dialogs[0] and "일괄 드롭 이전" in pg.inner_text("#xf-batch-st") and "0 / 1" in pg.inner_text("#xf-batch-st"), "일괄 이전 시작: asks once, shows the queue")
        xv = api("/api/fleet/state?v=main")["gather"]["xfer"]
        api("/api/fleet/report", dict(WK, xfer={"id": xv["t"], "st": "done", "n": 7, "drops": 1}))
        pg.wait_for_selector("#xf-batch-st:has-text('1 / 1')", timeout=8000)
        check("7" in pg.inner_text("#xf-batch-st"), "일괄 이전 끝: done count and moved items")
        api("/api/fleet/items", {"action": "unwatch", "id": 4000000})
        api("/api/fleet/hold", {"minutes": 30})                      # (the worker may be off shift at the wall-clock time the test runs: hold it on, as the owner would)
        pg.fill("#mx-keep", "100000"); dialogs.clear(); pg.click("#mx-start"); pg.wait_for_selector("#xf-result:has-text('상점')", timeout=6000)
        for _ in range(30):
            xv = api("/api/fleet/state?v=main")["gather"]["xfer"]
            if xv.get("kind") == "meso" and xv.get("on"):
                break
            time.sleep(.2)
        cmd = api("/api/fleet/report", dict(WK, ctl=10))["cmd"]
        check(len(dialogs) == 1 and xv["kind"] == "meso" and xv["keep"] == 100000 and cmd["action"] == "shopxfer" and cmd["target"] == "TowerChar", "메소 이전: asks once, the worker is told to buy from the tower's shop, keeping 100,000")
        api("/api/fleet/report", dict(WK, ctl=10, xfer={"id": xv["t"], "st": "done", "n": 2300000, "drops": 3}))
        pg.wait_for_selector("#xf-result:has-text('230만')", timeout=8000)
        check("옮긴 메소" in pg.inner_text("#xf-result"), "메소 이전 끝: the meso moved is shown in 만 units")
        shot(pg, "meso-move")

        # option B: passwords go to the server ONLY through POST /api/fleet/secrets; nowhere else, never in a URL, never back out
        outside = "".join(b for u, b in sent if not u.endswith("/api/fleet/secrets")) + "".join(urls)
        secret_posts = [b for u, b in sent if u.endswith("/api/fleet/secrets")]
        check(len(sent) > 15 and all(x not in outside for x in SECRETS), "passwords / OG email / proxy login are sent only to /api/fleet/secrets")
        check(secret_posts and any("PwAcc" in b for b in secret_posts), "the pasted records reached the secrets endpoint")
        back = ""
        for v in ("main", "part", "manage", "attention", "profiles", "all"):
            back += json.dumps(api(f"/api/fleet/state?v={v}"))
        back += json.dumps(api("/api/fleet/export")) + json.dumps(api("/api/farm/state"))
        check(not any(x in back for x in ("PwAcc", "proxyuser", "proxypass")), "no password ever comes back out of any state view")
        hook_posts = [b for u, b in sent if "z" * 30 in b]
        check(len(hook_posts) == 1 and all(u.endswith("/api/fleet/webhook") for u, b in sent if "z" * 30 in b) and "z" * 30 not in back and not any("z" * 30 in u for u in urls),
              "the webhook address was sent once, to /api/fleet/webhook only, never in a URL")
        check('"id":"user0@mail.com"' in "".join(b for u, b in sent).replace(" ", "") and "9.9.9.1:8080" in outside, "account ids and proxy IP:PORT were sent")
        # ---- 시세: prices copied from a public price file ----
        pg.click('.tab[data-view="meso"]'); pg.click('[data-sub="market"]'); pg.wait_for_selector("#mkt-list table")
        rows = [r.inner_text() for r in pg.locator("#mkt-list tbody tr").all()]
        check(len(rows) == 5 and rows[0].startswith("Emerald Earrings") and "9,999" in rows[0] and rows[1].startswith("Hat Accuracy") and "Joke Price Hat" not in "".join(rows),
              "시세: the stored prices are listed, the dearest first, items sold fewer than 5 times hidden")
        iron = next(r for r in rows if r.startswith("Iron Ore"))
        check("240" in iron and "222 ~ 250" in iron and "59,415" in iron, "시세: price, usual range and sales of an item")
        pg.uncheck("#mkt-thin"); pg.wait_for_selector("#mkt-list tbody tr:first-child:has-text('Joke Price Hat')")
        check("5억" in pg.locator("#mkt-list tbody tr").first.inner_text(), "시세: thin items can be shown; big amounts are written in 억 / 만")
        pg.check("#mkt-thin"); pg.wait_for_selector("#mkt-list tbody tr:first-child:has-text('Emerald')")
        check("maplestory-classic.com" in pg.inner_text("#mkt-src") and pg.locator('#mkt-src a[href="https://maplestory-classic.com/market"][rel~="noopener"]').count() == 1, "시세: the source is named and linked")
        check(pg.locator("#inj").count() == 0 and "<b id=inj>Bold</b>" in pg.inner_text("#mkt-list"), "시세: an item name from the file is shown as text, never as markup")
        pg.fill("#mkt-q", "potion"); pg.wait_for_selector("#mkt-count:text-is('1개')")
        check("Orange Potion" in pg.inner_text("#mkt-list") and "1개" in pg.inner_text("#mkt-count"), "시세: search by name")
        pg.fill("#mkt-q", ""); pg.select_option("#mkt-cat", "Equips"); pg.wait_for_selector("#mkt-list tbody tr:first-child:has-text('Emerald')")
        check("Emerald Earrings" in pg.inner_text("#mkt-list"), "시세: filter by category")
        pg.select_option("#mkt-cat", ""); pg.select_option("#mkt-sort", "sold"); pg.wait_for_selector("#mkt-list tbody tr:first-child:has-text('Iron Ore')")
        pg.select_option("#mkt-sort", "pd"); pg.wait_for_selector("#mkt-list tbody tr:first-child:has-text('Emerald')")
        check(True, "시세: the other sort orders work")
        pg.click("#mkt-refresh"); pg.wait_for_selector("#mkt-msg:has-text('꺼져')")
        check(True, "시세: the fetch-now button says the copying is switched off (MARKET_URL empty in this test)")
        # ---- 보유: meso + watched items of the reporting games, with prices ----
        api("/api/fleet/report", {"pc": 1, "role": "tower", "event": "heartbeat", "account": 999, "stage": "FIELD", "ctl": 9, "charName": "Tower", "meso": 2000000,
                                  "inv": [{"id": 2040002, "n": 4, "nm": "Hat Accuracy Scroll: Greater"}, {"id": 2040002, "n": 3, "nm": "Hat Accuracy Scroll: Greater"}, {"id": 2000000, "n": 9, "nm": "<i id=inj2>Potion</i>"},
                                          {"id": 91, "n": 1, "nm": "Work Gloves"}, {"id": 91, "n": 2, "nm": "Work Gloves", "o": "Critical Damage +1 <b id=inj3>x</b>"}]})
        pg.click('[data-sub="wealth"]'); pg.wait_for_selector("#wl-chars tbody tr")
        pg.fill("#look-q", "user0@"); pg.wait_for_selector("#look-pop .look-row")
        lk = pg.inner_text("#look-pop")
        check("user0@mail.com" in lk and "마지막 신호" in lk, f"계정 검색: one line with what is known about the account ({lk[:80]!r})")
        pg.keyboard.press("Escape"); pg.wait_for_selector("#look-pop", state="hidden")
        pg.click('[data-sub="groupv"]'); pg.wait_for_selector("#gv-list table, #gv-list .fkv")
        gvt = pg.inner_text("#sub-groupv")
        check("그룹 수익" in gvt and ("합계" in gvt or "그룹이 없어요" in gvt) and pg.locator("#gv-chart svg, #gv-chart .fkv").count() >= 1, "MESO › 그룹 수익: groups with their value and a per-day chart")
        pg.click('.tab[data-view="stats"]'); pg.wait_for_selector("#stat-recent table, #stat-recent .fkv")
        check(pg.locator("#view-stats").is_visible() and "직업별 21 run" in pg.inner_text("#view-stats"), "통계: the per-job screen opens")
        pg.click('.tab[data-view="meso"]')
        pg.click('[data-sub="wealth"]'); pg.wait_for_selector("#wl-chars tbody tr")
        check(pg.locator("#wl-sum .wl-card.gold").count() == 3 and pg.locator('#wl-sum img[src="/meso.png"]').count() == 1 and pg.locator('#wl-sum img[src="/scroll.png"]').count() == 1
              and pg.locator('#wl-items tr[data-id="2040002"] img[src="/scroll.png"]').count() == 1 and "메소 200만" in pg.inner_text("#page-sub"), "MESO: the meso pouch and scroll icons are used, and the title line carries the totals")
        cards = pg.inner_text("#wl-sum")
        check("2,000,000" in cards and "28,000" in cards and "2,028,000" in cards and "200만" in cards and "2.8만" in cards and "203만" in cards,
              "보유: meso, item value (7 x 4,000) and their sum are shown, in 만 units with the exact number below")
        row = pg.locator('#wl-items tr[data-id="2040002"]').inner_text()
        check("투구 명중 주문서 10%" in row and "자동" in row and "Hat Accuracy Scroll: Greater" in row and "4,000" in row and "2.8만" in row, "보유: the scroll with its Korean label, count, price and value")
        check(pg.locator("#wl-items tbody tr").count() == 33 and pg.locator("#wl-items tbody tr").first.get_attribute("data-id") == "2040002",
              "보유: the owner's 23 scrolls + the 21-run items that have no id yet are listed, the dearest first (items without a price last)")
        lid = pg.locator('#wl-items tr[data-name="Pan Lid"]').inner_text()
        check("냄비 뚜껑" in lid and "자동" in lid and "대기" in lid and pg.locator('#wl-items tr[data-name="Pan Lid"] button[data-act="ko"]').count() == 0
              and "귀고리 지력 주문서 60%" in pg.inner_text('#wl-items tr[data-name="Earring INT Scroll: Intermediate"]')
              and "단검 공격력 주문서 60%" in pg.inner_text('#wl-items tr[data-name="Dagger Attack Scroll: Intermediate"]'),
              "보유: Pan Lid, the earring scrolls and Jane's scrolls are listed by name before any game has one (ID: 대기)")
        wg = pg.locator('#wl-items tr[data-id="91"]').inner_text()
        check("노가다 목장갑" in wg and "Work Gloves" in wg and "옵션: Critical Damage +1 <b id=inj3>x</b> ×2" in wg and pg.locator("#inj3").count() == 0
              and pg.locator('#wl-items tr[data-name="Work Gloves"]').count() == 0 and "ID 대기 9개" in pg.inner_text("#wl-items-head"),
              "보유: a reported Work Gloves took the name's row (with its id), and the ones with an option line are shown apart, as text")
        pg.fill("#wl-add", "Ilbi Throwing-Stars, 2000001"); pg.click("#wl-add-btn"); pg.wait_for_selector('#wl-items tr[data-name="Ilbi Throwing-Stars"]')
        check(pg.locator('#wl-items tr[data-id="2000001"]').count() == 1, "보유: the add box takes names and ids together")
        pg.click('#wl-items tr[data-name="Ilbi Throwing-Stars"] button[data-act="unwatch"]'); pg.wait_for_selector('#wl-items tr[data-name="Ilbi Throwing-Stars"]', state="detached")
        pg.click('#wl-items tr[data-id="2000001"] button[data-act="unwatch"]'); pg.wait_for_selector('#wl-items tr[data-id="2000001"]', state="detached")
        check(True, "보유: a name row and an id row can be taken off")
        chars = pg.inner_text("#wl-chars")
        check("타워" in chars and "Tower" in chars and "200만" in chars and "투구 명중 주문서 10% ×7" in chars and "켜짐" in chars, "보유: the tower's row with its meso and items")
        pg.fill("#wl-add", "2000000"); pg.click("#wl-add-btn"); pg.wait_for_selector('#wl-items tr[data-id="2000000"]')
        check(pg.locator("#inj2").count() == 0 and "<i id=inj2>Potion</i>" in pg.inner_text('#wl-items tr[data-id="2000000"]'), "보유: an item added by id shows the remembered name, as text")
        pg.click('#wl-items tr[data-id="2000000"] button[data-act="unwatch"]'); pg.wait_for_selector('#wl-items tr[data-id="2000000"]', state="detached")
        pg.click('#wl-chars button[data-act="forget"]'); pg.wait_for_selector("#wl-chars tbody tr", state="detached")
        check("아직 없어요" in pg.inner_text("#wl-chars"), "보유: unwatch and forget work")
        check(not errs, f"js errors: {errs}")
        b.close()
finally:
    srv.terminate()
sys.exit(0 if ok else 1)
