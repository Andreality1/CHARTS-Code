import os
import tempfile
import time
import unittest

from candles import Bar
from hub import load_history
from store import CandleStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "candles.db")
        self.store = CandleStore(self.path)

    def test_save_is_idempotent(self):
        b = Bar(60, 1, 2, 0.5, 1.5, 3)
        self.store.save("M1", b)
        self.store.save("M1", b)  # same (tf, time): replaced, not duplicated
        self.assertEqual(self.store.count("M1"), 1)

    def test_survives_reopen(self):
        self.store.save_many("M1", [Bar(60, 1, 2, 0.5, 1.5, 3), Bar(120, 1.5, 2, 1, 1.8, 4)])
        self.store.db.close()
        reopened = CandleStore(self.path)
        rows = reopened.load("M1", since=0)
        self.assertEqual([r.time for r in rows], [60, 120])
        self.assertEqual(rows[1].close, 1.8)

    def test_load_respects_since_and_prune(self):
        self.store.save_many("M1", [Bar(t, 1, 1, 1, 1, 1) for t in (60, 120, 180)])
        self.assertEqual([r.time for r in self.store.load("M1", since=120)], [120, 180])
        self.store.prune("M1", before=150)
        self.assertEqual([r.time for r in self.store.load("M1", since=0)], [180])

    def test_timeframes_are_separate(self):
        self.store.save("M1", Bar(60, 1, 1, 1, 1, 1))
        self.store.save("H1", Bar(60, 9, 9, 9, 9, 9))
        self.assertEqual(self.store.count("M1"), 1)
        self.assertEqual(self.store.count("H1"), 1)


class HistoryFileTests(unittest.TestCase):
    def test_parses_export_and_sorts(self):
        path = os.path.join(tempfile.mkdtemp(), "gold_history.csv")
        with open(path, "w", encoding="ascii", newline="") as f:
            f.write("tf,unix_seconds_utc,open,high,low,close,volume\r\n")
            f.write("M1,120,2.0,2.5,1.9,2.2,10\r\n")
            f.write("M1,60,1.0,1.5,0.9,1.2,7\r\n")
            f.write("H1,3600,5,6,4,5.5,100\r\n")
            f.write("XX,1,1,1,1,1,1\r\n")  # unknown timeframe, ignored
        out = load_history(path, ["M1", "H1"])
        self.assertEqual([b.time for b in out["M1"]], [60, 120])
        self.assertEqual(out["M1"][0].close, 1.2)
        self.assertEqual(out["H1"][0].high, 6.0)

    def test_missing_history_file_is_empty(self):
        out = load_history(os.path.join(tempfile.mkdtemp(), "nope.csv"), ["M1"])
        self.assertEqual(out, {"M1": []})


if __name__ == "__main__":
    unittest.main()
