"""Typing rules for the character name: python tests/farm/test_typist.py (unit + a real server on a local port)."""
import json, os, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from typist import Typists  # noqa: E402

PORT, TOKEN, AGENT = 8797, "tok-typist", "agent-typist"
BASE = f"http://127.0.0.1:{PORT}"


def call(path, body, token=TOKEN):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class Unit(unittest.TestCase):
    def test_file_has_300_typists_without_sessions(self):
        t = Typists()
        self.assertEqual(t.count(), 300)
        out = t.answer({"account": "a@b.c"})["typist"]
        self.assertEqual(set(out), {"id", "base_mean_iki_ms", "params"})
        for k in ("mean_hold_ms", "hold_cv", "rollover_target", "corrected_error_prob", "iki_cv", "word_pause_prob", "pause_median_ms", "digraph_ratio"):
            self.assertIn(k, out["params"])

    def test_same_account_same_typist_and_explicit_id(self):
        t = Typists()
        self.assertEqual(t.answer({"account": "x"})["typist"]["id"], t.answer({"account": "x"})["typist"]["id"])
        ids = {t.answer({"account": f"acc{i}"})["typist"]["id"] for i in range(50)}
        self.assertGreater(len(ids), 30)
        self.assertEqual(t.answer({"account": "x", "id": 17})["typist"]["id"], 17)
        self.assertEqual(t.answer({"account": "x", "id": 999}), t.answer({"account": "x"}))
        self.assertIn("typist", t.answer({"id": True}))

    def test_missing_file(self):
        t = Typists(os.path.join(tempfile.mkdtemp(), "none.json"))
        self.assertEqual(t.answer({"account": "x"})["error"], "no_typists")


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        env = dict(os.environ, MARKET_URL="", PROXYCHECK_HOST="127.0.0.1", PROXYCHECK_PORT=str(PORT), PROXYCHECK_TOKEN=TOKEN,
                   FARM_AGENT_TOKEN=AGENT, PROXYCHECK_DATA_DIR=cls.dir)
        env.pop("PORT", None); env.pop("FARM_UNLOCK_PATTERN", None)
        cls.srv = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                urllib.request.urlopen(BASE + "/api/health", timeout=1); break
            except Exception:
                time.sleep(.1)

    @classmethod
    def tearDownClass(cls):
        cls.srv.terminate(); cls.srv.wait(10)

    def test_routes(self):
        for path in ("/api/fleet/typist", "/api/farm/typist"):
            for tok in (TOKEN, AGENT):
                st, body = call(path, {"account": "user1@mail.com", "pc": 1, "ctl": 11, "role": "worker"}, tok)
                self.assertEqual(st, 200)
                self.assertIn("params", body["typist"])
        st, _ = call("/api/fleet/typist", {"account": "x"}, "wrong")
        self.assertEqual(st, 401)


if __name__ == "__main__":
    unittest.main()
