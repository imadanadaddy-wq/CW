"""Headless-browser check of MAIN / PART / 관리. Run: python3 tests/farm/e2e_dash.py [--shots DIR] (needs playwright + chromium)."""
import json, os, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); PORT = 8796; TOKEN = "tok-abc"; BASE = f"http://127.0.0.1:{PORT}"
SHOTS = sys.argv[sys.argv.index("--shots") + 1] if "--shots" in sys.argv else None
env = dict(os.environ, PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(PORT), PROXYCHECK_TOKEN=TOKEN, PROXYCHECK_DATA_DIR=tempfile.mkdtemp()); env.pop("PORT", None); env.pop("FARM_UNLOCK_PATTERN", None)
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
        check([t.inner_text() for t in pg.locator(".tab").all()] == ["MAIN", "PART", "관리", "주의", "프록시 검사"], "tabs are MAIN / PART / 관리 / 주의 / 프록시 검사")
        check(pg.locator("#view-main").is_visible(), "MAIN opens first")
        pg.wait_for_selector("#main-alerts .guide"); check("처음이면" in pg.inner_text("#main-alerts"), "MAIN: empty state shows the setup steps")

        # ---- PART: PCs ----
        pg.click('button[data-view="part"]')
        pg.fill("#fleet-pc-no", "1"); pg.fill("#fleet-pc-sessions", "2"); pg.click("#fleet-pc-add")
        pg.wait_for_selector(".fleet-pc")

        # ---- 관리 › 계정: paste, counts only ----
        pg.click('button[data-view="manage"]'); pg.fill("#raw", LINES)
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
        dialogs.clear(); pg.click('#group-detail [data-act="ban"][data-login="user1@mail.com"]'); pg.wait_for_selector("#group-detail:has-text('주의 (멈춤')")
        check(len(dialogs) == 1 and "7일 격리" in dialogs[0], "계정 밴: the confirm says what will happen (held, proxy quarantined)")
        pg.wait_for_selector("#nav-attention:text-is('1')"); check(True, "주의 tab shows how many groups are held")
        pg.click('#group-detail [data-act="to_attention"]'); pg.wait_for_selector("#att-groups .att-g")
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
        check(pg.input_value("#att-hook") == "" and "webhooks" not in pg.inner_text("#view-attention"), "웹훅: saved, field emptied, the address is not shown again")
        hook_back = "".join(json.dumps(api(f"/api/fleet/state?v={v}")) for v in ("main", "manage", "attention", "all")) + json.dumps(api("/api/fleet/export")) + json.dumps(api("/api/farm/state"))
        check(api("/api/fleet/state?v=attention")["attention"]["webhook"]["set"] is True and "z" * 30 not in hook_back and "webhooks/" not in hook_back, "웹훅: state says 'set' only, the address never comes back out")
        pg.click("#att-hook-clear"); pg.wait_for_selector("#att-hook-state:has-text('설정 안 됨')", timeout=6000)      # (so nothing below is ever sent anywhere)
        check(api("/api/fleet/state?v=attention")["attention"]["webhook"]["set"] is False, "웹훅: 삭제 removes it")
        pg.click('button[data-view="manage"]'); pg.wait_for_selector("#group-detail:has-text('밴으로 빠짐')")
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
        pg.wait_for_selector("#main-donuts .donut")
        pg.wait_for_selector("#main-donuts:has-text('1 / 1')")
        check("6" in pg.inner_text("#main-donuts"), "MAIN: 6 accounts")
        check(pg.locator("#main-pcs .pc-card").count() == 1 and pg.locator("#main-pcs .sq").count() == 2, "MAIN: 1 PC card with 2 session squares")
        check(pg.locator("#lv-list").is_visible() and pg.locator("#soon-list").is_visible() and pg.locator("#farm-log div").count() >= 1, "MAIN: leveling / soon-ON / event log")
        check(pg.locator(".farm-card").count() == 0, "MAIN: no per-account cards")
        pg.locator("#farm-settings-box summary").click(); pg.wait_for_selector("#fs-target"); pg.fill("#fs-target", "20"); pg.click("#fs-save")
        pg.wait_for_selector("#lv-head:has-text('목표 Lv20')"); check(True, "MAIN: settings save")
        pg.locator("#farm-settings-box summary").click()
        shot(pg, "main")
        pg.click('button[data-view="part"]'); pg.wait_for_selector(".tl-row")
        check(pg.locator(".tl-row").count() == 2, "PART: 2 session bars")
        check(pg.locator(".tl-bar .tl-segs > div").count() >= 6, "PART: 3+ colored segments per bar")
        check(pg.locator("#view-part table").count() == 0, "PART: no table")
        pg.locator(".tl-row").first.click(); pg.wait_for_selector(".part-d")
        check("교대 1" in pg.inner_text("#part-detail") and "@mail.com" in pg.inner_text("#part-detail"), "PART: row click shows the session's 3 accounts")
        shot(pg, "part")

        # ---- light polling: unchanged views answer 304 and the DOM is left alone ----
        pg.click('button[data-view="main"]'); pg.wait_for_selector("#main-donuts .donut"); pg.wait_for_timeout(1500)
        pg.evaluate("window.__m = 0; new MutationObserver((l) => { window.__m += l.length; }).observe(document.getElementById('main-pcs'), {childList: true, subtree: true, attributes: true, characterData: true})")
        statuses.clear(); pg.wait_for_timeout(11500)
        check(len(statuses) >= 2 and all(s == 304 for s in statuses), f"idle polls are 304 Not Modified {statuses}")
        check(pg.evaluate("window.__m") == 0, "idle polls do not touch the PC cards")
        # ---- slow / unreachable server: the last data stays on screen ----
        pg.route("**/api/fleet/state*", lambda r: r.abort())
        pg.wait_for_selector("#fleet-conn:has-text('서버 응답이 늦어요')", timeout=15000)
        check(pg.locator("#main-pcs .pc-card").count() == 1 and "1 / 1" in pg.inner_text("#main-donuts"), "server down: the page keeps showing the last data")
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
        pg.click('button[data-view="proxy"]')
        check(pg.locator("#view-proxy").is_visible() and pg.locator("#run").is_visible() and pg.locator("#view-main").is_hidden(), "프록시 검사 탭: opens with the check form")
        pg.click('button[data-view="main"]')
        pg.click('button[data-view="manage"]'); pg.click('button[data-sub="groups"]')
        pg.check("#group-auto"); pg.wait_for_selector("#group-msg:has-text('자동 보충을 켰어요')", timeout=6000)
        check(api("/api/fleet/state?v=manage")["autoRefill"] is True, "그룹: 자동 보충 switch reaches the server")
        pg.uncheck("#group-auto"); pg.wait_for_selector("#group-msg:has-text('자동 보충을 껐어요')", timeout=6000)
        check(api("/api/fleet/state?v=manage")["autoRefill"] is False, "그룹: 자동 보충 can be switched off again")
        pg.click('button[data-view="main"]')

        # option B: passwords go to the server ONLY through POST /api/fleet/secrets; nowhere else, never in a URL, never back out
        outside = "".join(b for u, b in sent if not u.endswith("/api/fleet/secrets")) + "".join(urls)
        secret_posts = [b for u, b in sent if u.endswith("/api/fleet/secrets")]
        check(len(sent) > 15 and all(x not in outside for x in SECRETS), "passwords / OG email / proxy login are sent only to /api/fleet/secrets")
        check(secret_posts and any("PwAcc" in b for b in secret_posts), "the pasted records reached the secrets endpoint")
        back = ""
        for v in ("main", "part", "manage", "attention", "all"):
            back += json.dumps(api(f"/api/fleet/state?v={v}"))
        back += json.dumps(api("/api/fleet/export")) + json.dumps(api("/api/farm/state"))
        check(not any(x in back for x in ("PwAcc", "proxyuser", "proxypass")), "no password ever comes back out of any state view")
        hook_posts = [b for u, b in sent if "z" * 30 in b]
        check(len(hook_posts) == 1 and all(u.endswith("/api/fleet/webhook") for u, b in sent if "z" * 30 in b) and "z" * 30 not in back and not any("z" * 30 in u for u in urls),
              "the webhook address was sent once, to /api/fleet/webhook only, never in a URL")
        check('"id":"user0@mail.com"' in "".join(b for u, b in sent).replace(" ", "") and "9.9.9.1:8080" in outside, "account ids and proxy IP:PORT were sent")
        check(not errs, f"js errors: {errs}")
        b.close()
finally:
    srv.terminate()
sys.exit(0 if ok else 1)
