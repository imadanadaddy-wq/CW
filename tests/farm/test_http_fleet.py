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
        env = dict(os.environ, MARKET_URL="", PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(PORT), PROXYCHECK_TOKEN=TOKEN, PROXYCHECK_DATA_DIR=cls.dir)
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


class AgentToken(unittest.TestCase):
    """FARM_AGENT_TOKEN: the dashboard token (the one the logo unlock hands out) cannot fetch ops that carry stored passwords."""
    PORT, AGENT = 8797, "tok-agent"

    @classmethod
    def setUpClass(cls):
        env = dict(os.environ, MARKET_URL="", PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(cls.PORT), PROXYCHECK_TOKEN=TOKEN, PROXYCHECK_DATA_DIR=tempfile.mkdtemp(),
                   FARM_AGENT_TOKEN=cls.AGENT)
        env.pop("PORT", None); env.pop("FARM_UNLOCK_PATTERN", None); env.pop("DISCORD_WEBHOOK_URL", None)
        cls.srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.PORT}/api/health", timeout=1); break
            except Exception:
                time.sleep(.1)

    @classmethod
    def tearDownClass(cls):
        if cls.srv.poll() is None:
            cls.srv.send_signal(signal.SIGTERM); cls.srv.wait(5)

    def call(self, path, body=None, token=TOKEN):
        h = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}{path}", data=json.dumps(body).encode() if body is not None else None, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_password_ops_only_for_the_controller_token_and_that_token_opens_nothing_else(self):
        self.call("/api/fleet/pc", {"pc": 1, "sessions": 1})
        st, r = self.call("/api/fleet/secrets", {"accounts": [{"id": f"a{i}", "pw": f"SECRETPW{i}"} for i in range(3)], "proxies": [{"ip": "5.5.5.5", "port": "80", "user": "u", "pw": "PXSECRET"}]})
        self.assertEqual((st, r.get("stored")), (200, 3))
        self.assertTrue(self.call("/api/fleet/group", {"action": "create", "b1": 1})[1]["ok"])
        self.assertTrue(self.call("/api/fleet/prov", {"action": "start", "pc": 1, "count": 1, "type": "socks5"})[1]["ok"])
        hello = {"pc": 1, "profiles": [], "proxies": [], "classes": ["Hero"], "stage": "LOGIN"}
        for _ in range(3):
            st, r = self.call("/api/fleet/hello", hello)                       # dashboard token: a command, but never a password
            self.assertEqual(st, 200)
            self.assertNotIn("SECRETPW", json.dumps(r)); self.assertNotIn("PXSECRET", json.dumps(r))
            self.assertEqual(r["ops"], [])
        st, r = self.call("/api/fleet/hello", hello, token=self.AGENT)
        self.assertEqual(st, 200)
        self.assertEqual([o["op"] for o in r["ops"]], ["create"])
        self.assertTrue(r["ops"][0]["password"].startswith("SECRETPW"))
        for path, body in (("/api/fleet/state?v=main", None), ("/api/fleet/export", None), ("/api/fleet/secrets", {"accounts": []}), ("/api/fleet/halt", {"action": "halt"}),
                           ("/api/fleet/webhook", {"action": "test"}), ("/api/farm/state", None), ("/api/app", None)):
            self.assertEqual(self.call(path, body, token=self.AGENT)[0], 401, path)
        self.assertEqual(self.call("/api/fleet/web", {"ask": True}, token=self.AGENT)[0], 200)
        self.assertEqual(self.call("/api/fleet/hello", hello, token="wrong")[0], 401)
        self.assertTrue(self.call("/api/fleet/state?v=manage")[1]["prov"]["agentToken"])


def _attention_view_chain_and_webhook_routes(self):
    st, _, body = call("/api/fleet/state?v=attention")
    self.assertEqual(st, 200)
    att = json.loads(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)["attention"]
    self.assertEqual(set(att), {"groups", "quarantine", "deletes", "autoDelete", "freeProxies", "webhook"})
    self.assertEqual(call("/api/fleet/chain", {"action": "nope"})[0], 200)
    self.assertIn(b"unknown action", call("/api/fleet/chain", {"action": "nope"})[2])
    st, _, body = call("/api/fleet/webhook", {"action": "set", "url": "https://example.com/x"})
    self.assertIn(b"not a Discord webhook URL", body)
    self.assertEqual(call("/api/fleet/chain", {"action": "unhold", "id": 1}, token="wrong")[0], 401)
    self.assertEqual(call("/api/fleet/webhook", {"action": "test"}, token="wrong")[0], 401)


Http.test_5b_attention_view_chain_and_webhook_routes = _attention_view_chain_and_webhook_routes      # numbered: before the SIGTERM test ends the server


class V1Mode(unittest.TestCase):
    """V1 mode: the hub only relays. Its own controls (old dashboard) are refused; the games, the agent and the typist still get through."""
    PORT = PORT + 1

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        env = dict(os.environ, MARKET_URL="", PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(cls.PORT), PROXYCHECK_TOKEN=TOKEN,
                   PROXYCHECK_DATA_DIR=cls.dir, V1_SYNC="1", MIRROR_URL="http://127.0.0.1:9", MIRROR_TOKEN="x")
        env.pop("PORT", None); env.pop("FARM_UNLOCK_PATTERN", None)
        cls.srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.PORT}/api/health", timeout=1); break
            except Exception:
                time.sleep(.1)

    @classmethod
    def tearDownClass(cls):
        if cls.srv.poll() is None:
            cls.srv.send_signal(signal.SIGTERM)
            cls.srv.wait(timeout=10)

    def post(self, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}{path}", data=json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_own_controls_are_refused_and_the_relay_stays_open(self):
        for path, body in (("/api/fleet/halt", {"action": "halt"}), ("/api/fleet/hold", {"minutes": 60}), ("/api/fleet/mark", {"target": "accounts", "items": [], "bad": True}),
                           ("/api/fleet/group", {"action": "clear"}), ("/api/fleet/force", {"logins": ["a"]}),
                           ("/api/fleet/import", {"accounts": []}), ("/api/farm/settings", {"targetLevel": 99}), ("/api/farm/account", {"id": "1", "action": "reset"})):
            code, out = self.post(path, body)
            self.assertEqual((code, out.get("error")), (409, "v1_mode"), path)
        self.assertEqual(self.post("/api/farm/hello", {"current": 1, "accounts": [{"id": 1, "name": "a"}]}), (200, {"cmd": {"action": "idle", "reason": "v1_mode"}}))
        code, out = self.post("/api/fleet/web", {"ask": True})
        self.assertEqual((code, out.get("ok")), (200, True))
        code, out = self.post("/api/fleet/hello", {"pc": 1, "role": "tower", "current": None, "profiles": [], "proxies": []})
        self.assertEqual((code, "cmd" in out), (200, True))
        code, out = self.post("/api/fleet/swap", {"seat": "9-9", "off": True})                     # RACER 전환 is gone (형, 2026-12-12)
        self.assertEqual((code, out.get("error")), (409, "v1_mode"))


if __name__ == "__main__":
    unittest.main()
