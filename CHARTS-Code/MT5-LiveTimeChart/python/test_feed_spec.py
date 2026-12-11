"""Offline tests for feed_spec.py: the memory map agrees with the code, and the presentation rules.

Run from the python folder:  python -m unittest -v test_feed_spec
"""

from __future__ import annotations

import csv
import tempfile
import time
import unittest
from pathlib import Path

import feed_spec as fs
import live_feed as lf


class MapAgreesWithCode(unittest.TestCase):
    def test_the_shipped_map_has_no_problems(self):
        self.assertEqual(fs.check_map(), [])

    def test_a_missing_map_is_reported(self):
        self.assertEqual(len(fs.check_map(Path("no_such_map.csv"))), 1)

    def test_a_wrong_offset_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "map.csv"
            with fs.MAP_FILE.open(newline="", encoding="utf-8") as src:
                rows = list(csv.DictReader(src))
            for r in rows:
                if r["kind"] == "quote" and r["name"] == "ask":
                    r["offset"] = "999"
            with path.open("w", newline="", encoding="utf-8") as dst:
                w = csv.DictWriter(dst, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
            problems = fs.check_map(path)
        self.assertTrue(any("quote ask" in p for p in problems), problems)

    def test_the_header_names_match_the_code_count(self):
        self.assertEqual(len(fs.HEADER_SLOTS), lf.NUM_SLOTS)


class PresentationRules(unittest.TestCase):
    def test_price_uses_the_symbols_digits(self):
        self.assertEqual(fs.price(3651.22, 3), "3651.220")
        self.assertEqual(fs.price(1.1, 5), "1.10000")

    def test_broker_time_is_shown_as_the_broker_clock(self):
        self.assertEqual(fs.broker_time(1_700_000_000), "2023-11-14 22:13:20")
        self.assertEqual(fs.broker_time(1_700_000_000, 1_700_000_000_123), "2023-11-14 22:13:20.123")

    def test_status_words_are_the_same_everywhere(self):
        snap = lf.decode_feed(lf.encode_feed("XAUUSDm", 1, 3, 0.001, 5, [1, 2, 0, 0, 0, 0, 0, 0],
                                             [0] * 8, [], published_utc=int(time.time())))
        self.assertEqual(fs.status_of(snap), "live")
        self.assertEqual(fs.status_of(snap, now=time.time() + 60), "STALE")
        stopped = lf.decode_feed(lf.encode_feed("XAUUSDm", 1, 3, 0.001, 5, [1, 2, 0, 0, 0, 0, 0, 0],
                                                [0] * 8, [], running=False, published_utc=int(time.time())))
        self.assertEqual(fs.status_of(stopped), "STOPPED")


class Bar:
    def __init__(self, t, o=1.0, h=2.0, l=0.5, c=1.5):
        self.time, self.open, self.high, self.low, self.close = t, o, h, l, c
        self.tick_volume, self.real_volume, self.spread = 3, 0, 30


def hist(t, o=1.0, h=2.0, l=0.5, c=1.5):
    return {"time": t, "open": o, "high": h, "low": l, "close": c, "tick_volume": 3, "real_volume": 0, "spread": 30}


class SourceRules(unittest.TestCase):
    def test_joined_bars_add_only_the_live_bars_after_the_week(self):
        week = [hist(60), hist(120)]
        joined = fs.joined_bars(week, [Bar(60), Bar(120), Bar(180), Bar(240)])
        self.assertEqual([b["time"] for b in joined], [60, 120, 180, 240])
        self.assertEqual(joined[0], week[0])                    # the week's own bars are kept as they are

    def test_joined_bars_with_no_week_gives_the_live_bars(self):
        self.assertEqual([b["time"] for b in fs.joined_bars([], [Bar(60)])], [60])

    def test_continuity_catches_a_wrong_count(self):
        rows = fs.continuity_rows([hist(60), hist(120)], {"count": 3, "last_bar_time": 120})
        self.assertFalse(dict((r[0], r[1]) for r in rows)["week file count matches its description"])
        self.assertTrue(all(r[1] for r in rows if "order" in r[0] or "last bar" in r[0]))

    def test_overlap_passes_when_the_bars_agree(self):
        rows = fs.overlap_rows([hist(60), hist(120)], [Bar(60), Bar(120), Bar(180)])
        self.assertTrue(all(r[1] for r in rows), rows)

    def test_overlap_catches_a_different_close(self):
        rows = fs.overlap_rows([hist(60, c=9.0), hist(120)], [Bar(60), Bar(120), Bar(180)])
        self.assertFalse(dict((r[0], r[1]) for r in rows)["overlapping bars identical"])

    def test_overlap_catches_a_gap_between_week_and_feed(self):
        rows = fs.overlap_rows([hist(60)], [Bar(600), Bar(660)])
        self.assertFalse(dict((r[0], r[1]) for r in rows)["live feed starts at or before the week file ends"])

    def test_overlap_catches_a_week_that_is_behind(self):
        rows = fs.overlap_rows([hist(60), hist(120)], [Bar(60), Bar(120), Bar(600), Bar(660), Bar(720)])
        self.assertFalse(dict((r[0], r[1]) for r in rows)["week file is current with the live feed"])


if __name__ == "__main__":
    unittest.main()
