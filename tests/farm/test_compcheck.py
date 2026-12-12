"""V1 PIT COMPONENTS 검사: V1 asks (checkReq), the hub checks the address and sends a short result back (feed "checks")."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from server import CompCheck  # noqa: E402


class FakeChecker:
    def __init__(self):
        self.calls = []

    def check(self, ip=None, wait=False):
        self.calls.append(ip)
        return {"passed": ip != "8.8.4.4", "ip_api": {"country_code": "US", "isp": "X", "proxy": False, "hosting": True},
                "scamalytics": {"ok": True, "fraud_score": 12, "risk": "low"}}


class CompCheckTest(unittest.TestCase):
    def test_checks_once_per_request_and_sends_short_result(self):
        got, fc = [], FakeChecker()
        cc = CompCheck(fc, got.extend)
        cc.want([{"name": "8.8.8.8:8000", "a": "8.8.8.8", "t": 1}, {"name": "8.8.4.4:8000:u:p", "a": "8.8.4.4", "t": 1},
                 {"name": "x", "a": "not-an-ip", "t": 1}, "junk"])
        cc.want([{"name": "8.8.8.8:8000", "a": "8.8.8.8", "t": 1}])          # the same request again (V1 read 1 s later)
        for _ in range(100):
            if len(got) >= 3:
                break
            time.sleep(0.02)
        self.assertEqual(fc.calls, ["8.8.8.8", "8.8.4.4"])
        by = {r["name"]: r for r in got}
        self.assertEqual((by["8.8.8.8:8000"]["passed"], by["8.8.8.8:8000"]["score"], by["8.8.8.8:8000"]["country"]), (True, 12, "US"))
        self.assertIs(by["8.8.4.4:8000:u:p"]["passed"], False)
        self.assertIn("IP", by["x"]["error"])
        self.assertNotIn("u:p", str([r for r in got if "error" in r]))
        cc.want([{"name": "8.8.8.8:8000", "a": "8.8.8.8", "t": 2}])          # asked again later: checked again
        for _ in range(100):
            if len(fc.calls) == 3:
                break
            time.sleep(0.02)
        self.assertEqual(len(fc.calls), 3)


if __name__ == "__main__":
    unittest.main()
