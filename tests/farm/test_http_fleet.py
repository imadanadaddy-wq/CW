"""HTTP layer of the dashboard API: python tests/farm/test_http_fleet.py (starts a real server on a local port)."""
import gzip, json, os, signal, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PORT, TOKEN = 8795, "tok-http"
BASE = f"http://127.0.0.1:{PORT}"


def call(path, body=None, headers=None, token=TOKEN):
    h = {"Authorization": "Bearer " + token, **(headers or {})}
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(BASE + path, data=data, headers=h), timeout=10) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        env = dict(os.environ, PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(PORT), PROXYCHECK_TOKEN=TOKEN, PROXYCHECK_DATA_DIR=cls.dir)
        env.pop("PORT", None); env.pop("FARM_UNLOCK_PATTERN", None)
        cls.srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                urllib.request.urlopen(BASE + "/api/health", timeout=1); break
            except Exception:
                time.sleep(.1)
        call("/api/fleet/pc", {"pc": 1, "sessions": 10})
        call("/api/fleet/import", {"accounts": [{"id": f"user{i}@mail.com", "password": "SECRET"} for i in range(30)]})
        call("/api/fleet/proxies", {"proxies": [f"9.9.9.{i}:80" for i in range(10)]})

    @classmethod
    def tearDownClass(cls):
        if cls.srv.poll() is None:
            cls.srv.terminate()

    def test_0_pages_carry_the_security_headers_and_writes_need_the_token(self):
        st, h, body = call("/", token="nope")
        self.assertEqual(st, 200)
        csp = h.get("Content-Security-Policy")
        for part in ("frame-ancestors 'none'", "object-src 'none'", "base-uri 'none'"):
            self.assertIn(part, csp)
        self.assertEqual((h.get("X-Frame-Options"), h.get("X-Content-Type-Options"), h.get("Referrer-Policy")), ("DENY", "nosniff", "no-referrer"))
        self.assertEqual(call("/api/health", token="nope")[1].get("X-Content-Type-Options"), "nosniff")
        for path in ("/api/fleet/halt", "/api/fleet/force", "/api/fleet/web", "/api/fleet/secrets", "/api/fleet/prov", "/api/fleet/group", "/api/fleet/hello"):
            self.assertEqual(call(path, {"action": "halt"}, token="nope")[0], 401, path)
        self.assertEqual(json.loads(call("/api/fleet/state?v=main")[2])["halt"]["on"], False)      # the refused halt did nothing

    def test_0b_halt_and_auto_refill_routes(self):
        self.assertTrue(json.loads(call("/api/fleet/halt", {"action": "halt"})[2])["halt"]["on"])
        st = json.loads(call("/api/fleet/state?v=main")[2])
        self.assertEqual((st["halt"]["on"], st["halt"]["reason"], st["agent"]), (True, "수동 정지", "never"))
        self.assertEqual(json.loads(call("/api/fleet/web", {"computers": [{"name": "1", "online": True}], "profiles": [], "complete": True})[2])["launch"], [])
        self.assertFalse(json.loads(call("/api/fleet/halt", {"action": "resume"})[2])["halt"]["on"])
        self.assertTrue(json.loads(call("/api/fleet/group", {"action": "auto", "on": True})[2])["autoRefill"])
        self.assertTrue(json.loads(call("/api/fleet/state?v=manage")[2])["autoRefill"])
        self.assertFalse(json.loads(call("/api/fleet/group", {"action": "auto", "on": False})[2])["autoRefill"])
        st, _, body = call("/api/fleet/web", {"computers": [{"name": "01", "online": True}, "junk", {"name": None}], "profiles": ["junk", {"name": 5}], "complete": True})
        self.assertEqual(st, 200, body)

    def test_1_state_needs_the_token(self):
        self.assertEqual(call("/api/fleet/state?v=main", token="nope")[0], 401)
        self.assertEqual(call("/api/fleet/export", token="nope")[0], 401)
        self.assertEqual(call("/api/fleet/cleanup", {"target": "accounts", "what": "all"}, token="nope")[0], 401)
        self.assertEqual(call("/api/fleet/state?v=bogus")[0], 400)

    def test_2_etag_304_and_gzip(self):
        status, h, raw = call("/api/fleet/state?v=part&pc=1", headers={"Accept-Encoding": "gzip"})
        self.assertEqual((status, h["Content-Encoding"]), (200, "gzip"))
        state = json.loads(gzip.decompress(raw))
        self.assertEqual(len(state["slots"]), 10)
        self.assertLess(len(raw), len(gzip.decompress(raw)) // 3)
        etag = h["ETag"]
        time.sleep(1.7)                                             # past the server-side cache: the content is rebuilt and still equal
        status, h2, raw2 = call("/api/fleet/state?v=part&pc=1", headers={"If-None-Match": etag})
        self.assertEqual((status, raw2, h2["ETag"]), (304, b"", etag))
        self.assertTrue(h2["X-Now"].isdigit())
        self.assertEqual(call("/api/fleet/state?v=part&pc=1", headers={"If-None-Match": "W/" + etag})[0], 304)
        status, h3, raw3 = call("/api/fleet/state?v=part&pc=1")       # no gzip asked -> plain JSON
        self.assertIsNone(h3["Content-Encoding"]); self.assertEqual(json.loads(raw3)["view"], "part")

    def test_3_a_dashboard_action_shows_up_at_once(self):
        etag = call("/api/fleet/state?v=manage")[1]["ETag"]
        status, _, raw = call("/api/fleet/group", {"action": "create", "b3": 1, "b1": 1})
        self.assertEqual(json.loads(raw)["created"], 4)
        status, h, raw = call("/api/fleet/state?v=manage", headers={"If-None-Match": etag})
        self.assertEqual(status, 200)
        st = json.loads(raw)
        self.assertEqual([f"{g[1]}-{g[2]}" for g in st["groups"]], ["1-1", "1-2", "1-3", "2-1"])
        self.assertNotIn("user0@mail.com", raw.decode())            # the list view carries no account names
        gid = st["groups"][0][0]
        detail = json.loads(call(f"/api/fleet/state?v=group&id={gid}")[2])["group"]
        self.assertEqual((detail["name"], len(detail["accounts"]), detail["seat"]), ("1-1", 3, "1-1"))

    def test_4_cleanup_mark_undo_export_layout(self):
        self.assertEqual(json.loads(call("/api/fleet/mark", {"target": "proxies", "items": ["9.9.9.0:80"], "bad": True})[2])["changed"], 1)
        st = json.loads(call("/api/fleet/state?v=manage")[2])
        self.assertEqual(st["groups"][0][3], "proxy"); self.assertEqual(st["groups"][1][3], "ok")
        dry = json.loads(call("/api/fleet/cleanup", {"target": "accounts", "what": "unplaced", "dry": True})[2])
        self.assertEqual(dry, {"ok": True, "count": 18, "groups": 0})
        self.assertEqual(json.loads(call("/api/fleet/cleanup", {"target": "accounts", "what": "unplaced"})[2])["removed"], 18)
        self.assertEqual(json.loads(call("/api/fleet/state?v=manage")[2])["accounts"]["total"], 12)
        self.assertTrue(json.loads(call("/api/fleet/undo", {})[2])["ok"])
        self.assertEqual(json.loads(call("/api/fleet/state?v=manage")[2])["accounts"]["total"], 30)
        status, _, raw = call("/api/fleet/export")
        lay = json.loads(raw)
        self.assertEqual((status, len(lay["accounts"]), len(lay["groups"]), lay["proxyBad"]), (200, 30, 4, ["9.9.9.0:80"]))
        self.assertNotIn("SECRET", raw.decode())
        self.assertTrue(json.loads(call("/api/fleet/layout", {"layout": lay})[2])["ok"])
        self.assertIn("error", json.loads(call("/api/fleet/layout", {"layout": {"v": 9}})[2]))
        self.assertEqual(call("/api/fleet/cleanup", [1])[0], 400)

    def test_5_long_lists_fit_but_other_routes_stay_small(self):
        big = {"accounts": [{"id": f"long{i:05d}@example-mail.com"} for i in range(4000)]}
        self.assertGreater(len(json.dumps(big)), 64 * 1024)
        status, _, raw = call("/api/fleet/import", big)
        self.assertEqual((status, json.loads(raw)["added"]), (200, 4000))
        self.assertEqual(json.loads(call("/api/fleet/cleanup", {"target": "accounts", "what": "not_in", "keep": [f"user{i}@mail.com" for i in range(30)]})[2])["removed"], 4000)
        self.assertEqual(call("/api/fleet/pc", b'{"pc": 1, "sessions": 10, "pad": "' + b"x" * 70000 + b'"}')[0], 413)

    def test_6_sigterm_writes_the_state(self):
        call("/api/fleet/pc", {"pc": 7, "sessions": 1})
        self.srv.send_signal(signal.SIGTERM)                        # what a redeploy does: nothing may be lost
        self.srv.wait(timeout=10)
        with open(os.path.join(self.dir, "farm_state.json"), encoding="utf-8") as handle:
            saved = json.load(handle)
        self.assertIn("7", saved["fleet"]["pcs"])
        self.assertNotIn("SECRET", json.dumps(saved))


if __name__ == "__main__":
    unittest.main()
