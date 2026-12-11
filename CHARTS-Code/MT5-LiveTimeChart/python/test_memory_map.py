"""Tests that memory_map.csv matches the layout in live_feed.py, and that the offsets in it read real values.

Run from the python folder:  python -m unittest -v test_memory_map
"""

from __future__ import annotations

import csv
import struct
import unittest
from pathlib import Path

import live_feed as lf

MAP = Path(__file__).with_name("memory_map.csv")
HEADER_NAMES = [
    "magic", "layout_version", "total_bytes", "header_bytes", "seq", "status", "timeframe", "digits", "point",
    "closed_capacity", "closed_count", "live_offset", "forming_offset", "closed_offset", "bar_bytes", "publishes",
    "published_utc", "last_bar_time", "tick_offset", "tick_capacity", "tick_count", "newest_tick_seq", "tick_bytes",
    "publish_ns",
]


def rows() -> list[dict]:
    with MAP.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def header_row(name: str) -> dict:
    return next(r for r in rows() if r["kind"] == "header" and r["name"] == name)


class MemoryMapMatchesCode(unittest.TestCase):
    def test_header_slots_are_at_eight_bytes_each_in_code_order(self):
        self.assertEqual(len(HEADER_NAMES), lf.NUM_SLOTS)
        for index, name in enumerate(HEADER_NAMES):
            self.assertEqual(int(header_row(name)["offset"]), index * 8, name)

    def test_regions_match_the_code_constants(self):
        names = {r["name"]: r for r in rows() if r["kind"] == "symbol"}
        self.assertEqual(int(names["symbol_name"]["offset"]), lf.NAME_OFFSET)
        quote = [r for r in rows() if r["kind"] == "quote"]
        self.assertEqual({int(r["offset"]) for r in quote}, {lf.LIVE_OFFSET + 8 * i for i in range(8)})
        forming = [r for r in rows() if r["kind"] == "forming"]
        self.assertEqual({int(r["offset"]) for r in forming}, {lf.FORMING_OFFSET + 8 * i for i in range(8)})
        bars = [r for r in rows() if r["kind"] == "closed_bar"]
        self.assertEqual({int(r["offset"]) for r in bars}, {lf.CLOSED_OFFSET + 8 * i for i in range(8)})
        self.assertEqual({int(r["stride"]) for r in bars}, {lf.BAR_BYTES})

    def test_quote_and_bar_field_orders_match_the_decoder(self):
        quote = [r["name"] for r in rows() if r["kind"] == "quote"]
        self.assertEqual(quote, list(lf.Quote._fields))
        bar = [r["name"] for r in rows() if r["kind"] == "closed_bar"]
        self.assertEqual(bar, list(lf.Bar._fields))
        tick = [r["name"] for r in rows() if r["kind"] == "tick"]
        self.assertEqual(tick, list(lf.Tick._fields))


class MemoryMapReadsRealValues(unittest.TestCase):
    """Build a block with known values, then read every bar and quote field only by the offsets in the CSV."""

    def setUp(self):
        closed = [[1_700_000_000.0 + 60 * i, 2650.0 + i, 2650.6 + i, 2649.8 + i, 2650.4 + i, 10.0 + i, 0.0, 30.0]
                  for i in range(3)]
        quote = [2650.2, 2650.5, 0.0, 9.0, 1001.0, 0.0, 0.0, 30.0]
        forming = [1_700_000_000.0 + 180, 2650.5, 2651.5, 2650.0, 2651.0, 4.0, 0.0, 30.0]
        ticks = [[1.0, 1001.0, 2650.2, 2650.5, 0.0, 9.0, 0.0, 0.0]]
        self.blob = lf.encode_feed("XAUUSDm", 1, 3, 0.001, 500, quote, forming, closed,
                                   tick_capacity=20, ticks=ticks)
        self.closed = closed

    def field(self, offset: int) -> float:
        return struct.unpack_from("<d", self.blob, offset)[0]

    def test_header_values_read_from_the_csv_offsets(self):
        self.assertEqual(self.field(int(header_row("magic")["offset"])), float(lf.MAGIC))
        self.assertEqual(self.field(int(header_row("closed_count")["offset"])), 3.0)
        self.assertEqual(self.field(int(header_row("publishes")["offset"])), 1.0)

    def test_closed_bars_read_from_the_csv_offsets(self):
        count = int(self.field(int(header_row("closed_count")["offset"])))
        bar_rows = [r for r in rows() if r["kind"] == "closed_bar"]
        for k in range(count):
            for r in bar_rows:
                got = self.field(int(r["offset"]) + k * int(r["stride"]))
                expect = self.closed[k][lf.Bar._fields.index(r["name"])]
                self.assertEqual(got, expect, f"bar {k} {r['name']}")

    def test_quote_and_first_tick_read_from_the_csv_offsets(self):
        quote = {r["name"]: int(r["offset"]) for r in rows() if r["kind"] == "quote"}
        self.assertEqual(self.field(quote["bid"]), 2650.2)
        self.assertEqual(self.field(quote["time_msc"]), 1001.0)
        # Tick rows start at tick_offset (header slot 18), which is after the 500 bar slots at capacity 500.
        tick_offset = lf.CLOSED_OFFSET + 500 * lf.BAR_BYTES
        self.assertEqual(self.field(tick_offset + 0), 1.0)     # seq of row 0
        self.assertEqual(self.field(tick_offset + 16), 2650.2)  # bid of row 0


if __name__ == "__main__":
    unittest.main()
