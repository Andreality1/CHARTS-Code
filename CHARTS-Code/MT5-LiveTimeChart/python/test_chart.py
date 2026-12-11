"""Tests for chart_app.py: the chart geometry, the text it shows, and what the window draws.

Run from the python folder:  python -m unittest -v
"""

from __future__ import annotations

import tkinter as tk
import unittest

import chart_app as ca
from live_feed import Bar, Tick, decode_feed, decode_ticks, encode_feed

BOX = ca.Box(10.0, 100.0, 510.0, 500.0)
QUOTE = [2650.2, 2650.5, 0.0, 9.0, 1_700_000_000_500.0, 2.0, 0.0, 30.0]
FORMING = [1_700_000_060.0, 2650.5, 2651.5, 2650.0, 2651.0, 4.0, 0.0, 30.0]
CLOSED = [[1_700_000_000.0, 2650.0, 2651.0, 2649.0, 2650.5, 10.0, 0.0, 30.0]]


def bar(time: int, o: float, h: float, lo: float, c: float) -> Bar:
    return Bar(time, o, h, lo, c, 1, 0, 30)


def sample(bars: int = 40, ticks: int = 5):
    """A feed with `bars` closed bars, a forming bar and `ticks` ticks, laid out the way feeder.py writes it."""
    closed = [[1_700_000_000.0 + 60 * i, 2650.0 + 0.1 * i, 2650.6 + 0.1 * i, 2649.8 + 0.1 * i,
               2650.4 + 0.1 * i, 10.0 + i, 0.0, 30.0] for i in range(bars)]
    forming = [1_700_000_000.0 + 60 * bars, 2654.0, 2654.5, 2653.9, 2654.2, 4.0, 0.0, 30.0]
    now_msc = (1_700_000_000 + 60 * bars) * 1000 + 500
    quote = [2654.2, 2654.5, 0.0, 9.0, float(now_msc), 2.0, 0.0, 30.0]
    rows = [[float(seq), float(now_msc - (ticks - seq) * 100), 2654.2, 2654.5, 0.0, 1.0, 2.0, 0.0]
            for seq in range(1, ticks + 1)]
    blob = encode_feed("XAUUSDm", 1, 3, 0.001, 60, quote, forming, closed, publishes=12, seq=2,
                       tick_capacity=20, ticks=rows)
    return decode_feed(blob), decode_ticks(blob)


class GeometryTests(unittest.TestCase):
    def test_price_range_keeps_every_price_inside_with_a_margin(self):
        lo, hi = ca.price_range([10.0, 20.0], min_span=1.0)
        self.assertAlmostEqual(lo, 10.0 - 0.6)
        self.assertAlmostEqual(hi, 20.0 + 0.6)

    def test_price_range_is_never_narrower_than_the_minimum(self):
        lo, hi = ca.price_range([5.0, 5.0], min_span=2.0)
        self.assertGreaterEqual(hi - lo, 2.0)
        self.assertLess(lo, 5.0)
        self.assertGreater(hi, 5.0)

    def test_price_scale_puts_high_on_top_and_low_on_the_bottom(self):
        self.assertAlmostEqual(ca.y_of(20.0, 10.0, 20.0, BOX), BOX.top)
        self.assertAlmostEqual(ca.y_of(10.0, 10.0, 20.0, BOX), BOX.bottom)
        self.assertAlmostEqual(ca.y_of(15.0, 10.0, 20.0, BOX), (BOX.top + BOX.bottom) / 2)

    def test_rising_candle_edges_follow_the_bar_prices(self):
        (c,) = ca.candles([bar(1, 10.0, 14.0, 8.0, 12.0)], 8.0, 14.0, BOX)   # open 10, close 12
        self.assertTrue(c.up)
        self.assertAlmostEqual(c.wick_top, BOX.top)          # high 14 is on the top edge
        self.assertAlmostEqual(c.wick_bottom, BOX.bottom)    # low 8 is on the bottom edge
        self.assertAlmostEqual(c.body_top, ca.y_of(12.0, 8.0, 14.0, BOX))
        self.assertAlmostEqual(c.body_bottom, ca.y_of(10.0, 8.0, 14.0, BOX))

    def test_falling_candle_is_down_and_a_flat_bar_keeps_a_visible_body(self):
        (down,) = ca.candles([bar(1, 12.0, 13.0, 9.0, 10.0)], 9.0, 13.0, BOX)
        self.assertFalse(down.up)
        (flat,) = ca.candles([bar(1, 11.0, 11.0, 11.0, 11.0)], 10.0, 12.0, BOX)
        self.assertGreaterEqual(flat.body_bottom - flat.body_top, 1.0)

    def test_close_labels_are_pushed_apart_and_far_ones_stay_put(self):
        self.assertEqual(ca.apart(100.0, 200.0, 14.0), (100.0, 200.0))
        a, b = ca.apart(100.0, 101.0, 14.0)
        self.assertAlmostEqual(b - a, 14.0)
        self.assertAlmostEqual((a + b) / 2, 100.5)
        a, b = ca.apart(101.0, 100.0, 14.0)                  # the first stays the first
        self.assertAlmostEqual(a - b, 14.0)

    def test_candles_are_spaced_from_left_to_right_inside_the_box(self):
        bars = [bar(i, 10.0, 11.0, 9.0, 10.5) for i in range(4)]
        xs = [c.x for c in ca.candles(bars, 9.0, 11.0, BOX)]
        self.assertEqual(xs, sorted(xs))
        self.assertTrue(all(BOX.left < x < BOX.right for x in xs))
        self.assertEqual(ca.candles([], 9.0, 11.0, BOX), [])


class TextTests(unittest.TestCase):
    def test_tick_line_shows_seq_time_bid_ask_and_volume(self):
        line = ca.tick_line(Tick(7, 1_700_000_000_123, 2650.2, 2650.5, 0.0, 3, 2, 0.0), 3)
        self.assertIn("22:13:20.123", line)
        self.assertIn("2650.200", line)
        self.assertIn("2650.500", line)
        self.assertTrue(line.lstrip().startswith("7 "))
        self.assertTrue(line.endswith("    3"))

    def test_header_reports_the_quote_the_forming_bar_and_the_feed(self):
        snap = decode_feed(encode_feed("XAUUSDm", 1, 3, 0.001, 5, QUOTE, FORMING, CLOSED,
                                       publishes=12, seq=2))
        lines = ca.header_lines(snap, newest_seq=9, delay_ms=0.25)
        self.assertIn("XAUUSDm", lines[0])
        self.assertIn("M1", lines[0])
        self.assertIn("bid 2650.200", lines[0])
        self.assertIn("ask 2650.500", lines[0])
        self.assertIn("spread 30 pts", lines[0])
        self.assertIn("V 4", lines[1])
        self.assertIn("C 2650.500", lines[2])
        self.assertIn("newest tick #9", lines[3])
        self.assertIn("feeder to chart 0.25 ms", lines[3])


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"Tk needs a display: {exc}")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.canvas = tk.Canvas(self.root, width=1000, height=600)
        self.view = ca.ChartView(self.canvas, bars_shown=30)
        self.snap, self.ticks = sample()

    def draw(self, snap, ticks, status="live", note=""):
        self.view.draw(snap, ticks, status, note, 0.2, width=1000, height=600)

    def texts(self, tag="all"):
        return [self.canvas.itemcget(i, "text") for i in self.canvas.find_withtag(tag)
                if self.canvas.type(i) == "text"]

    def test_one_candle_per_visible_bar_plus_the_forming_bar(self):
        self.draw(self.snap, self.ticks)
        self.assertEqual(len(self.canvas.find_withtag("candle")), 31)     # 30 closed bars + forming
        self.assertEqual(len(self.canvas.find_withtag("forming")), 1)

    def test_candles_stay_inside_the_chart_and_the_forming_bar_is_the_newest(self):
        self.draw(self.snap, self.ticks)
        candles_drawn = [self.canvas.coords(i) for i in self.canvas.find_withtag("candle")]
        for x0, y0, x1, y1 in candles_drawn:
            self.assertTrue(0 <= x0 < x1 <= 1000)
            self.assertTrue(ca.HEADER_H <= y0 < y1 <= 600 - ca.TIME_AXIS_H)
        forming = self.canvas.coords(self.canvas.find_withtag("forming")[0])
        self.assertEqual(max(c[2] for c in candles_drawn), forming[2])

    def test_bid_and_ask_are_drawn_as_a_line_and_a_label_each(self):
        self.draw(self.snap, self.ticks)
        self.assertEqual(len(self.canvas.find_withtag("bid")), 2)
        self.assertEqual(len(self.canvas.find_withtag("ask")), 2)
        self.assertTrue(any(t.startswith("bid 2654.200") for t in self.texts("bid")))

    def test_bid_and_ask_labels_do_not_overlap_when_the_prices_are_close(self):
        self.draw(self.snap, self.ticks)            # bid 2654.2 and ask 2654.5 are close on this scale
        label_y = {}
        for tag in ("bid", "ask"):
            for item in self.canvas.find_withtag(tag):
                if self.canvas.type(item) == "text":
                    label_y[tag] = self.canvas.coords(item)[1]
        self.assertGreaterEqual(abs(label_y["bid"] - label_y["ask"]), ca.LABEL_GAP_PX - 0.01)

    def test_tick_panel_lists_each_stored_tick_newest_first(self):
        self.draw(self.snap, self.ticks)
        rows = self.texts("tick_row")
        self.assertEqual(len(rows), 5)
        self.assertTrue(rows[0].lstrip().startswith("5 "))
        self.assertTrue(rows[-1].lstrip().startswith("1 "))

    def test_header_shows_symbol_status_and_the_newest_tick(self):
        self.draw(self.snap, self.ticks, status="live")
        self.assertTrue(any("XAUUSDm" in t for t in self.texts("header")))
        self.assertEqual(self.texts("status"), ["live"])
        self.assertTrue(any("newest tick #5" in t for t in self.texts("header")))

    def test_stale_status_shows_the_reason_next_to_it(self):
        self.draw(self.snap, self.ticks, status="STALE", note="waiting for the feeder (Local)")
        self.assertEqual(self.texts("status"), ["STALE: waiting for the feeder (Local)"])

    def test_waiting_screen_when_no_feed_has_been_read(self):
        self.draw(None, None, status="waiting", note="waiting for the feeder (Local\\MT5LIVE_XAUUSDm_M1)")
        texts = self.texts()
        self.assertEqual(len(texts), 1)
        self.assertIn("waiting for the feeder", texts[0])

    def test_empty_feed_says_no_bars_yet(self):
        snap = decode_feed(encode_feed("XAUUSDm", 1, 3, 0.001, 60, [0.0] * 8, [0.0] * 8, [],
                                       publishes=1, seq=2))
        self.view.draw(snap, None, "live", "", None, width=1000, height=600)
        self.assertIn("no bars yet", self.texts())
        self.assertIn("no ticks yet", self.texts())


if __name__ == "__main__":
    unittest.main()
