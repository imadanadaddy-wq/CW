"""Load benchmark for the dashboard. Run: python3 tests/farm/bench_fleet.py [--browser]

Starts a real server, fills it with 20 PCs x 10 sessions, 600 accounts, 200 proxies and 200 groups, keeps
40 controller reports per second running (200 clients, one heartbeat every 5 s) and measures what the
dashboard polls: response size (plain and gzip), latency, and how often a poll returns 304. With --browser
it also measures the CPU time Chromium spends on each tab during 20 s of polling (needs playwright).
Uses only the HTTP API, so the same script runs against older versions for a before/after comparison.
"""
import gzip, json, os, statistics, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PORT, TOKEN = 8797, "bench-token"
BASE = f"http://127.0.0.1:{PORT}"
PCS, SESSIONS, ACCOUNTS, PROXIES = 20, 10, 600, 200


def call(path, body=None, etag=None, gz=True):
    """-> (status, raw bytes on the wire, decoded text, etag, seconds)"""
    headers = {"Authorization": "Bearer " + TOKEN}
    if gz:
        headers["Accept-Encoding"] = "gzip"
    if etag:
        headers["If-None-Match"] = etag
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            text = gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw
            return r.status, raw, text.decode(), r.headers.get("ETag"), time.perf_counter() - t
    except urllib.error.HTTPError as e:
        return e.code, b"", "", etag, time.perf_counter() - t


def post(path, body):
    return json.loads(call(path, body)[2] or "{}")


def populate():
    for pc in range(1, PCS + 1):
        post("/api/fleet/pc", {"pc": pc, "sessions": SESSIONS})
    ids = [f"user{i:03d}@mail.com" for i in range(ACCOUNTS)]
    for k in range(0, ACCOUNTS, 300):
        post("/api/fleet/import", {"accounts": [{"id": x} for x in ids[k:k + 300]]})
    post("/api/fleet/proxies", {"proxies": [f"10.{i // 250}.{i % 250}.7:8080" for i in range(PROXIES)]})
    r = post("/api/fleet/group", {"action": "create", "b10": PCS})
    if not r.get("ok"):
        post("/api/fleet/group", {"action": "auto", "unit": 10})          # older servers
    profiles = [{"id": 1000 + i, "name": ids[i], "running": False} for i in range(ACCOUNTS)]
    post("/api/fleet/hello", {"pc": 1, "current": 1000, "profiles": profiles, "proxies": [], "classes": ["Hero", "Paladin"], "stage": "FIELD"})


def load(stop, lat):
    """One controller thread: 4 heartbeats a second, spread over the accounts."""
    n = 0
    while not stop.is_set():
        i = (n * 7 + threading.get_ident()) % ACCOUNTS
        s = call("/api/fleet/report", {"pc": i % PCS + 1, "account": str(1000 + i), "event": "heartbeat", "stage": "FIELD", "level": 3 + n % 9}, gz=False)
        lat.append(s[4])
        n += 1
        stop.wait(0.25)


def poll(paths, seconds=12, every=0.5):
    out = {}
    for name, path in paths:
        sizes, wire, lat, etag, n304 = [], [], [], None, 0
        end = time.time() + seconds
        while time.time() < end:
            status, raw, text, etag, dt = call(path, etag=etag)
            lat.append(dt)
            if status == 304:
                n304 += 1
            else:
                sizes.append(len(text.encode())); wire.append(len(raw))
            time.sleep(every)
        out[name] = {"json_bytes": max(sizes) if sizes else 0, "wire_bytes": max(wire) if wire else 0,
                     "p50_ms": round(statistics.median(lat) * 1000, 1), "p95_ms": round(sorted(lat)[int(len(lat) * .95) - 1] * 1000, 1),
                     "polls": len(lat), "not_modified": n304}
    return out


def browser():
    from playwright.sync_api import sync_playwright
    res = {}
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_context(viewport={"width": 1900, "height": 1000}).new_page()
        pg.add_init_script(f"localStorage.setItem('proxycheck-token','{TOKEN}')")
        got = []
        pg.on("response", lambda r: got.append(r.status) if "/api/f" in r.url and r.request.method == "GET" else None)
        pg.goto(BASE + "/")
        cdp = pg.context.new_cdp_session(pg)
        cdp.send("Performance.enable")
        for view, tab in (("main", "main"), ("part", "sched"), ("manage", "profile")):      # the server view each screen's first inner tab reads
            pg.click(f'button[data-view="{tab}"]')
            pg.wait_for_timeout(2500)
            m0 = {m["name"]: m["value"] for m in cdp.send("Performance.getMetrics")["metrics"]}
            got.clear()
            pg.wait_for_timeout(20000)
            m1 = {m["name"]: m["value"] for m in cdp.send("Performance.getMetrics")["metrics"]}
            res[view] = {"script_ms": round((m1["ScriptDuration"] - m0["ScriptDuration"]) * 1000), "layout_ms": round((m1["LayoutDuration"] - m0["LayoutDuration"]) * 1000),
                         "style_ms": round((m1["RecalcStyleDuration"] - m0["RecalcStyleDuration"]) * 1000), "task_ms": round((m1["TaskDuration"] - m0["TaskDuration"]) * 1000),
                         "dom_nodes": int(m1["Nodes"]), "polls": len(got), "polls_304": got.count(304)}
        b.close()
    return res


def main():
    env = dict(os.environ, MARKET_URL="", PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(PORT), PROXYCHECK_TOKEN=TOKEN, PROXYCHECK_DATA_DIR=tempfile.mkdtemp())
    env.pop("PORT", None); env.pop("FARM_UNLOCK_PATTERN", None)
    srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(80):
            try:
                urllib.request.urlopen(BASE + "/api/health", timeout=1); break
            except Exception:
                time.sleep(.1)
        t = time.perf_counter(); populate(); setup = time.perf_counter() - t
        stop, lat = threading.Event(), []
        threads = [threading.Thread(target=load, args=(stop, lat), daemon=True) for _ in range(10)]
        for th in threads:
            th.start()
        time.sleep(20)          # every client has reported once: the steady state a running farm is in
        result = {"setup_s": round(setup, 2), "polls": poll([("main", "/api/fleet/state?v=main"), ("main_farm_state", "/api/farm/state"),
                                                           ("part", "/api/fleet/state?v=part&pc=1"), ("manage", "/api/fleet/state?v=manage")])}
        if "--browser" in sys.argv:
            result["browser_20s"] = browser()
        stop.set()
        for th in threads:
            th.join(timeout=5)
        result["controller_report"] = {"count": len(lat), "p50_ms": round(statistics.median(lat) * 1000, 1), "p95_ms": round(sorted(lat)[int(len(lat) * .95) - 1] * 1000, 1)}
        print(json.dumps(result, indent=1))
    finally:
        srv.terminate()


if __name__ == "__main__":
    main()
