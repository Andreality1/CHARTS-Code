import os
import tempfile
import unittest

from hub import FileTail, Hub


class FileTailTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "gold_feed.csv")

    def write(self, text, mode="a"):
        with open(self.path, mode, encoding="ascii", newline="") as f:
            f.write(text)

    def test_missing_file_returns_nothing(self):
        self.assertEqual(FileTail(self.path).read_new(), [])

    def test_header_skipped_and_rows_parsed(self):
        self.write("unix_seconds_utc,bid,ask\r\n60,2000.10,2000.30\r\n", "w")
        rows = FileTail(self.path).read_new()
        self.assertEqual(rows, [(60, 2000.10, 2000.30)])

    def test_incremental_and_partial_line(self):
        self.write("60,2000.10,2000.30\r\n61,2001", "w")
        tail = FileTail(self.path)
        self.assertEqual(len(tail.read_new()), 1)   # partial line waits
        self.write(".00,2001.20\r\n")
        self.assertEqual(tail.read_new(), [(61, 2001.0, 2001.2)])
        self.assertEqual(tail.read_new(), [])        # nothing new

    def test_file_reset_is_handled(self):
        self.write("60,1.0,1.1\r\n120,2.0,2.1\r\n", "w")
        tail = FileTail(self.path)
        tail.read_new()
        self.write("180,3.0,3.1\r\n", "w")          # shorter file
        self.assertEqual(tail.read_new(), [(180, 3.0, 3.1)])

    def test_malformed_lines_ignored(self):
        self.write("garbage\r\n60,abc,1\r\n70,1.0,1.1\r\n", "w")
        self.assertEqual(FileTail(self.path).read_new(), [(70, 1.0, 1.1)])


class HubTests(unittest.TestCase):
    def test_hub_builds_bid_candles(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "gold_feed.csv")
        with open(path, "w", encoding="ascii", newline="") as f:
            f.write("unix_seconds_utc,bid,ask\r\n60,2000.00,2000.30\r\n90,2002.00,2002.30\r\n120,2001.00,2001.30\r\n")
        cfg = {"symbol": "XAUUSD", "timeframes": ["M1"], "mt4_export_file": path,
               "mt4_history_file": os.path.join(d, "none.csv"), "history_days": 7,
               "hub": {"host": "127.0.0.1", "port": 0, "max_bars_per_tf": 100, "reconnect_seconds": 5,
                       "db_file": os.path.join(d, "candles.db")}}
        hub = Hub(cfg)
        hub.poll_once()
        bars = hub.candles_for("M1")
        self.assertEqual(bars[0]["open"], 2000.0)
        self.assertEqual(bars[0]["high"], 2002.0)   # bid, not ask
        self.assertEqual(hub.status()["ticks_seen"], 3)


if __name__ == "__main__":
    unittest.main()
