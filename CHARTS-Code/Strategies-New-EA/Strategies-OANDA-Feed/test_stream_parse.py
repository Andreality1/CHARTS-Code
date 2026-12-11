import json
import unittest

from oanda_stream import parse_time, price_from_line, stream_url


class ParseTests(unittest.TestCase):
    def test_nanosecond_time(self):
        ts = parse_time("2026-11-27T14:30:00.123456789Z")
        self.assertAlmostEqual(ts, 1795789800.123456, places=3)

    def test_time_without_fraction(self):
        self.assertEqual(parse_time("1970-01-01T00:00:10Z"), 10.0)

    def test_price_line_mid(self):
        line = json.dumps({
            "type": "PRICE",
            "time": "1970-01-01T00:01:00.000000000Z",
            "bids": [{"price": "2000.10", "liquidity": 1000000}],
            "asks": [{"price": "2000.30", "liquidity": 1000000}],
        })
        ts, mid, bid, ask = price_from_line(line)
        self.assertEqual(ts, 60.0)
        self.assertAlmostEqual(mid, 2000.20)
        self.assertEqual((bid, ask), (2000.10, 2000.30))

    def test_heartbeat_ignored(self):
        self.assertIsNone(price_from_line(json.dumps({"type": "HEARTBEAT", "time": "1970-01-01T00:00:00Z"})))

    def test_url_uses_practice_host(self):
        self.assertEqual(
            stream_url("101-001", "practice"),
            "https://stream-fxpractice.oanda.com/v3/accounts/101-001/pricing/stream?instruments=XAU_USD",
        )


if __name__ == "__main__":
    unittest.main()
