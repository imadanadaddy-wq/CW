"""Hidden-unlock tests. Run: python tests/farm/test_unlock.py"""
import json, os, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from server import Unlocker  # noqa: E402


class UnlockerTest(unittest.TestCase):
    def test_lockout_and_recovery(self):
        t = [1000.0]
        u = Unlocker("30112", clock=lambda: t[0])
        self.assertEqual([u.attempt("11111") for _ in range(5)], ["bad"] * 5)
        self.assertEqual(u.attempt("30112"), "locked")          # even the right pattern is refused while locked
        t[0] += Unlocker.WINDOW + 1
        self.assertEqual(u.attempt("30112"), "ok")

    def test_rejects_non_digits_and_other_types(self):
        u = Unlocker("30112")
        for bad in ("3011a", "", None, 30112, ["3", "0"]):
            self.assertEqual(u.attempt(bad), "bad")


class ServerTest(unittest.TestCase):
    PORT, TOKEN, PATTERN = 8795, "secret-token-xyz", "30112"

    @classmethod
    def setUpClass(cls):
        env = dict(os.environ, MARKET_URL="", PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(cls.PORT), PROXYCHECK_TOKEN=cls.TOKEN,
                   PROXYCHECK_DATA_DIR=tempfile.mkdtemp(), FARM_UNLOCK_PATTERN=cls.PATTERN)
        env.pop("PORT", None)
        cls.srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "server.py")], env=env, cwd=ROOT,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.PORT}/api/health", timeout=1); break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.srv.terminate()

    def call(self, path, body=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(f"http://127.0.0.1:{self.PORT}{path}", headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_public_page_is_only_the_shell_and_never_contains_the_token(self):
        status, body = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn("logo", body)
        self.assertNotIn("DASH", body)       # the dashboard markup is not public
        self.assertNotIn(self.TOKEN, body)
        self.assertEqual(self.call("/api/app")[0], 401)
        self.assertEqual(self.call("/api/farm/state")[0], 401)

    def test_zz_unlock_flow(self):                  # runs last: it burns failed attempts
        for _ in range(4):
            self.assertEqual(self.call("/api/unlock", {"pattern": "00000"})[0], 403)
        status, body = self.call("/api/unlock", {"pattern": self.PATTERN})
        self.assertEqual(status, 200)
        token = json.loads(body)["token"]
        self.assertEqual(token, self.TOKEN)
        status, page = self.call("/api/app", token=token)
        self.assertEqual(status, 200)
        self.assertIn("DASH", page)
        for _ in range(5):
            self.call("/api/unlock", {"pattern": "11111"})
        self.assertEqual(self.call("/api/unlock", {"pattern": self.PATTERN})[0], 429)


if __name__ == "__main__":
    unittest.main()
