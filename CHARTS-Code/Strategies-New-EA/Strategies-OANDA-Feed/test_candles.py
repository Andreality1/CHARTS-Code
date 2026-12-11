import unittest

from candles import CandleBuilder, FeedCandles, TIMEFRAMES


class CandleBuilderTests(unittest.TestCase):
    def test_ohlc_within_one_minute(self):
        b = CandleBuilder(60)
        self.assertIsNone(b.on_tick(60, 2000.0))    # bar 60 opens
        self.assertIsNone(b.on_tick(75, 2005.0))
        self.assertIsNone(b.on_tick(90, 1998.0))
        self.assertIsNone(b.on_tick(119, 2001.0))
        closed = b.on_tick(120, 2002.0)              # next bar: closes bar 60
        self.assertEqual(closed.time, 60)
        self.assertEqual((closed.open, closed.high, closed.low, closed.close), (2000.0, 2005.0, 1998.0, 2001.0))
        self.assertEqual(closed.ticks, 4)
        self.assertEqual(b.forming.time, 120)

    def test_boundary_tick_starts_new_bar(self):
        b = CandleBuilder(60)
        b.on_tick(59, 1.0)
        closed = b.on_tick(60, 2.0)                  # exactly on boundary
        self.assertEqual(closed.time, 0)
        self.assertEqual(b.forming.time, 60)

    def test_gap_with_no_ticks_skips_bars(self):
        b = CandleBuilder(60)
        b.on_tick(0, 1.0)
        closed = b.on_tick(300, 2.0)                 # 5-minute gap
        self.assertEqual(closed.time, 0)
        self.assertEqual(b.forming.time, 300)        # no empty bars invented
        self.assertEqual(len(b.closed), 1)

    def test_late_tick_is_dropped(self):
        b = CandleBuilder(60)
        b.on_tick(60, 2000.0)
        b.on_tick(120, 2010.0)                       # closes bar 60
        self.assertIsNone(b.on_tick(70, 9999.0))     # late tick for bar 60
        self.assertEqual(b.closed[-1].high, 2000.0)  # closed bar untouched
        self.assertEqual(b.forming.high, 2010.0)

    def test_keep_limit(self):
        b = CandleBuilder(60, keep=3)
        for m in range(10):
            b.on_tick(m * 60, float(m))
        self.assertEqual(len(b.closed), 3)
        self.assertEqual(b.closed[-1].time, 8 * 60)

    def test_seed_then_live(self):
        b = CandleBuilder(60)
        from candles import Bar
        b.seed([Bar(0, 1, 1, 1, 1, 1)])
        self.assertEqual(len(b.closed), 1)
        self.assertIsNone(b.forming)
        b.on_tick(60, 2.0)
        self.assertEqual(b.forming.time, 60)


class FeedCandlesTests(unittest.TestCase):
    def test_all_timeframes_present(self):
        f = FeedCandles()
        self.assertEqual(set(f.builders), set(TIMEFRAMES))

    def test_h1_bar_closes_at_hour(self):
        f = FeedCandles()
        f.on_tick(3600 * 5 + 10, 100.0)
        closed = f.on_tick(3600 * 6, 101.0)
        self.assertIn("H1", closed)
        self.assertEqual(closed["H1"].time, 3600 * 5)
        self.assertEqual(closed["M5"].time, 3600 * 5)  # M5 closes at the same hour boundary
        rows = f.snapshot("H1")
        self.assertEqual(rows[-1]["time"], 3600 * 6)  # forming bar is last


if __name__ == "__main__":
    unittest.main()
