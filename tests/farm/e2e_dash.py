"""Headless-browser check of MAIN / PART / 관리. Run: python3 tests/farm/e2e_dash.py (needs playwright + chromium)."""
import json, os, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); PORT = 8796; TOKEN = "tok-abc"; BASE = f"http://127.0.0.1:{PORT}"
env = dict(os.environ, PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(PORT), PROXYCHECK_TOKEN=TOKEN, PROXYCHECK_DATA_DIR=tempfile.mkdtemp()); env.pop("PORT", None); env.pop("FARM_UNLOCK_PATTERN", None)
srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(50):
    try: urllib.request.urlopen(BASE + "/api/health", timeout=1); break
    except Exception: time.sleep(.1)
LINES = "\n".join(f"user{i}@mail.com:PwAcc{i}|og{i}@mail.com:PwMail{i}|10.0.0.{i}:80:pu{i}:PwProxy{i}" for i in range(7))
sent, ok = [], True
def check(c, m):
    global ok; print(("PASS " if c else "FAIL ") + m); ok = ok and c
try:
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_context(viewport={"width": 1900, "height": 1000}).new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("request", lambda r: sent.append(r.post_data or "") if r.method == "POST" else None)
        pg.add_init_script(f"localStorage.setItem('proxycheck-token','{TOKEN}')")
        pg.goto(BASE + "/")
        check([t.inner_text() for t in pg.locator(".tab").all()] == ["MAIN", "PART", "관리"], "tabs are MAIN / PART / 관리")
        check(pg.locator("#view-main").is_visible(), "MAIN opens first")
        pg.click('button[data-view="part"]')
        pg.fill("#fleet-pc-no", "1"); pg.fill("#fleet-pc-sessions", "2"); pg.click("#fleet-pc-add")
        pg.wait_for_selector(".fleet-pc")
        pg.click('button[data-view="manage"]'); pg.fill("#raw", LINES)
        pg.click("#fleet-import"); pg.wait_for_selector("#fleet-import-msg:has-text('총 7')", timeout=6000)
        pg.click('button[data-sub="proxies"]'); pg.fill("#proxy-raw", "9.9.9.1:8080:u:p\n9.9.9.2:8081\n9.9.9.3:82\nbad")
        pg.click("#pool-add"); pg.wait_for_selector("#pool-msg:has-text('총 3개')", timeout=6000)
        check("9.9.9.1:8080" in pg.inner_text("#pool-lines"), "proxy list shows host:port")
        pg.click('button[data-sub="groups"]'); pg.click('button[data-unit="1"]'); pg.click("#group-auto")
        pg.wait_for_selector("#group-msg:has-text('세션 2개')", timeout=6000)
        check("묶음" in pg.inner_text("#group-lines") and "9.9.9." in pg.inner_text("#group-lines"), "groups listed with accounts and proxy")
        pg.click('button[data-view="main"]')
        pg.wait_for_selector("#main-donuts .donut")
        check("0 / 1" in pg.inner_text("#main-donuts"), "MAIN: PC 0 / 1 on (no client yet)")
        check("7" in pg.inner_text("#main-donuts"), "MAIN: 7 accounts")
        check(pg.locator("#main-pcs .pc-card").count() == 1, "MAIN: 1 PC card")
        pg.click('button[data-view="part"]'); pg.wait_for_selector(".tl-row")
        check(pg.locator(".tl-row").count() == 2, "PART: 2 session bars")
        check(pg.locator(".tl-bar .tl-segs > div").count() >= 6, "PART: 3+ colored segments per bar")
        pg.screenshot(path="/tmp/part.png", full_page=True)
        blob = "".join(sent)
        check(all(x not in blob for x in ("PwAcc", "PwMail", "PwProxy", "og0@mail.com", "pu0", "10.0.0.")), "no password / OG email / typed proxy left the browser")
        check(not errs, f"js errors: {errs}")
        b.close()
finally:
    srv.terminate()
sys.exit(0 if ok else 1)
