"""Item prices copied once a day from a public price file (market.py). No network: the fetcher is a function given by the test.
Run: python3 tests/farm/test_market.py"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import market
from market import Market, clean_items, EVERY_MS, RETRY_MS, MIN_GAP_MS

T0 = 1_800_000_000_000


def price_file(n=40, **extra):
    items = [{"n": f"Item {i}", "s": f"item-{i}", "k": "Etc" if i % 2 else "Use", "p": 100 + i, "p25": 90 + i, "p75": 110 + i, "lo": 1, "hi": 9999,
              "sold": 1000 - i, "asks": 50, "ask": 105 + i, "sellers": 7, "st": 0.9, "last": "2026-12-05T14:31:09Z", "h": [["2026-12-04", 100, 5]]} for i in range(n)]
    return json.dumps({"updatedAt": "2026-12-05T15:00:56+00:00", "lowDataBelow": 5, "items": items, **extra}).encode()


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class Feed:
    def __init__(self, body=None):
        self.body, self.calls, self.fail = body if body is not None else price_file(), [], None

    def __call__(self, url):
        self.calls.append(url)
        if self.fail:
            raise self.fail
        return self.body


class Copy(unittest.TestCase):
    def test_the_file_is_copied_once_a_day_and_only_prices_are_kept(self):
        clock, feed = Clock(), Feed()
        m = Market(None, fetcher=feed, clock=clock)
        self.assertTrue(m.due())
        self.assertTrue(m.tick())
        self.assertEqual(feed.calls, [market.DEFAULT_URL])                             # one request brings every item
        self.assertEqual(len(m.s["items"]), 40)
        it = m.s["items"][3]
        self.assertEqual(it, {"n": "Item 3", "p": 103, "s": "item-3", "k": "Etc", "p25": 93, "p75": 113, "lo": 1, "hi": 9999, "sold": 997,
                              "asks": 50, "ask": 108, "sellers": 7, "last": "2026-12-05T14:31:09Z"})      # no history, no unknown fields
        self.assertEqual(m.s["updatedAt"], "2026-12-05T15:00:56+00:00")
        for step in (60_000, 3600_000, EVERY_MS - 3600_000 - 60_000 - 1):
            clock.t += step
            self.assertFalse(m.tick())                                                 # not again within the day
        clock.t += 1
        self.assertTrue(m.tick())
        self.assertEqual(len(feed.calls), 2)

    def test_a_failure_keeps_the_stored_prices_and_is_tried_again_an_hour_later(self):
        clock, feed = Clock(), Feed()
        m = Market(None, fetcher=feed, clock=clock)
        m.tick()
        clock.t += EVERY_MS
        for bad in (OSError("timed out"), None):
            feed.fail, feed.body = bad, b"<html>maintenance</html>"
            self.assertTrue(m.tick())
            self.assertEqual(len(m.s["items"]), 40)                                    # what we had stays
            self.assertTrue(m.s["error"])
            self.assertFalse(m.tick())                                                 # not hammered
            clock.t += RETRY_MS - 1
            self.assertFalse(m.tick())
            clock.t += 1
        feed.fail, feed.body = None, price_file(25)
        self.assertTrue(m.tick())
        self.assertEqual((len(m.s["items"]), m.s["error"]), (25, ""))

    def test_a_reply_that_is_not_the_price_file_never_replaces_the_prices(self):
        clock = Clock()
        for body in (b"{}", b"[]", b'{"items": "x"}', price_file(5), b'{"items": [{"n": "A"}]}', b"\xff\xfe"):
            feed = Feed()
            m = Market(None, fetcher=feed, clock=clock)
            m.fetch()
            clock.t += EVERY_MS
            feed.body = body
            self.assertIn("error", m.fetch(), body[:20])
            self.assertEqual(len(m.s["items"]), 40, body[:20])
            clock.t += EVERY_MS

    def test_the_button_never_asks_twice_within_ten_minutes(self):
        clock, feed = Clock(), Feed()
        m = Market(None, fetcher=feed, clock=clock)
        m.fetch()
        r = m.refresh_now()
        self.assertEqual(r["error"], "too_soon")
        self.assertEqual(r["waitSec"], MIN_GAP_MS // 1000 + 1)
        clock.t += MIN_GAP_MS
        self.assertEqual(m.refresh_now(), {"ok": True})
        self.assertEqual(Market(None, url="", fetcher=feed, clock=clock).refresh_now(), {"error": "disabled"})
        self.assertFalse(Market(None, url="", fetcher=feed, clock=clock).due())        # MARKET_URL="" switches the copying off

    def test_the_copy_survives_a_restart_and_a_restart_does_not_ask_again(self):
        clock, feed = Clock(), Feed()
        path = os.path.join(tempfile.mkdtemp(), "market.json")
        Market(path, fetcher=feed, clock=clock).fetch()
        clock.t += 5 * 60_000
        m = Market(path, fetcher=feed, clock=clock)                                    # a redeploy
        self.assertEqual(len(m.s["items"]), 40)
        self.assertFalse(m.due())
        self.assertEqual(m.refresh_now()["error"], "too_soon")                         # the gap is counted from the copy on disk too
        self.assertEqual(len(feed.calls), 1)
        with open(path, "w") as handle:
            handle.write("{broken")
        self.assertEqual(Market(path, fetcher=feed, clock=clock).s["items"], [])       # an unreadable file: empty, copied again


class Cleaning(unittest.TestCase):
    def test_every_value_is_checked_and_cut(self):
        rows = clean_items([
            {"n": "Good", "p": 10, "s": "good-1", "k": "Etc", "sold": 3.0, "ask": 12.345, "u": "set"},
            {"n": "<img src=x onerror=alert(1)>\n\x00" + "x" * 200, "p": 1, "s": "../../etc", "k": 5, "last": "yesterday", "sold": -1, "asks": True, "hi": 1e99, "lo": float("nan")},
            {"n": "", "p": 5}, {"n": "NoPrice"}, {"n": "BadPrice", "p": "12"}, {"n": 7, "p": 1}, "text", None, 3,
        ])
        self.assertEqual(rows[0], {"n": "Good", "p": 10, "s": "good-1", "k": "Etc", "sold": 3, "ask": 12.35, "u": "set"})
        self.assertEqual(len(rows), 2)
        self.assertEqual(set(rows[1]), {"n", "p"})                                     # only the checked name and price are left
        self.assertEqual(len(rows[1]["n"]), 80)
        self.assertNotIn("\n", rows[1]["n"])
        self.assertEqual(clean_items({"a": 1}), [])
        self.assertEqual(len(clean_items([{"n": f"I{i}", "p": 1} for i in range(market.MAX_ITEMS + 50)])), market.MAX_ITEMS)

    def test_only_https(self):
        for url in ("http://example.com/market.json", "file:///etc/passwd", "ftp://x/y"):
            with self.assertRaises(ValueError):
                market.http_get(url)


class View(unittest.TestCase):
    def test_the_dashboard_view_names_the_source_and_is_cached(self):
        clock, feed = Clock(), Feed()
        m = Market(None, fetcher=feed, clock=clock)
        etag0, body0, _ = m.response()
        v = json.loads(body0)
        self.assertEqual((v["enabled"], v["count"], v["fetchedAt"], v["source"], v["everyHours"]), (True, 0, None, "maplestory-classic.com", 24))
        m.fetch()
        etag1, body1, packed = m.response()
        v = json.loads(body1)
        self.assertNotEqual(etag0, etag1)
        self.assertEqual((v["count"], v["fetchedAt"], v["error"], v["sourcePage"]), (40, T0, "", "https://maplestory-classic.com/market"))
        self.assertIsNotNone(packed)
        self.assertEqual(m.response()[0], etag1)                                       # unchanged: the same answer (a 304 for the browser)


if __name__ == "__main__":
    unittest.main()
