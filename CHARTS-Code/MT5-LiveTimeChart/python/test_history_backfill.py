"""Offline tests for history_backfill.py: the forming bar is left out, the file round-trips, the meta is right.

Run from the python folder:  python -m unittest -v test_history_backfill
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import feed_spec
import history_backfill as hb


def bar(t: int, close: float = 1.0) -> tuple:
    return (t, close, close + 1, close - 1, close, 10, 0, 30)


class ClosedOnly(unittest.TestCase):
    def test_the_forming_bar_is_dropped(self):
        rows = [bar(120), bar(60), bar(180)]
        self.assertEqual([r[0] for r in hb.closed_only(rows, forming_time=180)], [60, 120])

    def test_without_a_forming_time_everything_is_kept_in_order(self):
        self.assertEqual([r[0] for r in hb.closed_only([bar(120), bar(60)], None)], [60, 120])


class WriteAndRead(unittest.TestCase):
    def test_round_trip_through_the_history_loader(self):
        rows = [bar(60, 2650.0), bar(120, 2651.0)]
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "XAUUSDm_M1_history"
            meta = hb.meta_for("XAUUSDm", "M1", 7, rows, 3)
            csv_path, json_path = hb.write_history(rows, base, meta)
            bars, got = feed_spec.load_history(csv_path)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0]["time"], 60)
        self.assertEqual(bars[1]["close"], 2651.0)
        self.assertEqual(got["count"], 2)
        self.assertEqual(got["first_bar_time"], 60)
        self.assertEqual(got["last_bar_time"], 120)
        self.assertEqual(got["digits"], 3)

    def test_no_temporary_files_are_left_behind(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "h"
            hb.write_history([bar(60)], base, hb.meta_for("XAUUSDm", "M1", 7, [bar(60)], 3))
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["h.csv", "h.json"])


class FollowRules(unittest.TestCase):
    class B:                                    # stands in for a feed Bar
        def __init__(self, t):
            self.time, self.open, self.high, self.low, self.close = t, 1.0, 2.0, 0.5, 1.5
            self.tick_volume, self.real_volume, self.spread = 3, 0, 30

    def test_only_bars_newer_than_the_file_are_taken(self):
        got = hb.new_bars([self.B(60), self.B(120), self.B(180)], last_time=120)
        self.assertEqual([r[0] for r in got], [180])

    def test_nothing_new_gives_no_rows(self):
        self.assertEqual(hb.new_bars([self.B(60)], last_time=60), [])

    def test_a_gap_is_counted_in_missing_bars(self):
        self.assertEqual(hb.gap_after(last_time=60, first_new=60 * 4, step=60), 2)
        self.assertEqual(hb.gap_after(last_time=60, first_new=120, step=60), 0)
        self.assertEqual(hb.gap_after(last_time=0, first_new=120, step=60), 0)

    def test_append_adds_rows_at_the_end_and_keeps_the_header(self):
        rows = [bar(60, 2650.0)]
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "h"
            csv_path, _ = hb.write_history(rows, base, hb.meta_for("XAUUSDm", "M1", 7, rows, 3))
            hb.append_rows(csv_path, [bar(120, 2651.0)])
            bars, _ = feed_spec.load_history(csv_path)
        self.assertEqual([b["time"] for b in bars], [60, 120])
        self.assertEqual(bars[1]["close"], 2651.0)


if __name__ == "__main__":
    unittest.main()
