"""Smoke tests for the dashboard server: python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server  # noqa: E402
from notify import Notifier  # noqa: E402
from secrets_store import SecretStore  # noqa: E402

HOOK = "https://discord.com/api/webhooks/12345678/" + "a" * 40


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        store = SecretStore(os.path.join(cls.tmp.name, "secrets.enc"), "k")
        cls.sent = []
        hook = Notifier(store, post=lambda url, payload: (cls.sent.append(payload) or (204, None)))
        handler = server.make_handler(None, "tok", b"<html>page</html>", server.Unlocker("123"), b"<html>shell</html>", hook)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.hook = hook
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.tmp.cleanup()

    def req(self, path, body=None, token="tok"):
        headers = {"Authorization": "Bearer " + token} if token else {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=headers)) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_health_and_pages(self):
        self.assertEqual(self.req("/api/health", token=None)[0], 200)
        self.assertIn(b"shell", self.req("/", token=None)[1])
        self.assertEqual(self.req("/api/app", token=None)[0], 401)
        self.assertIn(b"page", self.req("/api/app")[1])

    def test_unlock(self):
        self.assertEqual(self.req("/api/unlock", {"pattern": "999"}, token=None)[0], 403)
        status, body = self.req("/api/unlock", {"pattern": "123"}, token=None)
        self.assertEqual((status, json.loads(body)["token"]), (200, "tok"))

    def test_webhook(self):
        self.assertEqual(self.req("/api/webhook", token=None)[0], 401)
        status, body = self.req("/api/webhook", {"action": "set", "url": HOOK})
        self.assertTrue(json.loads(body)["webhook"]["set"])
        self.assertNotIn(HOOK.encode(), body)
        self.req("/api/webhook", {"action": "test"})
        self.hook.flush()
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(json.loads(self.req("/api/webhook", {"action": "clear"})[1])["webhook"]["set"])

    def test_removed_routes_are_gone(self):
        for path in ("/api/farm/state", "/api/fleet/state", "/api/market", "/api/proxy-check?ip=1.1.1.1", "/setup.cmd"):
            self.assertEqual(self.req(path)[0], 404, path)


if __name__ == "__main__":
    unittest.main()
