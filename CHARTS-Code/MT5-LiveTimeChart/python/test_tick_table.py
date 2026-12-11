"""Tests for tick_table.TickTable: the table changes only when the feed's last ticks differ from it."""

from __future__ import annotations

import types
import unittest

from live_feed import Tick
from tick_table import TickTable


def tk(seq: int, bid: float | None = None) -> Tick:
    price = 2650.0 + seq * 0.01 if bid is None else bid
    return Tick(seq, 1_790_000_000_000 + seq * 100, price, price + 0.3, 0.0, seq, 0, 0.0)


def ticks(first: int, last: int) -> list[Tick]:
    return [tk(s) for s in range(first, last + 1)]


class FakeFeed:
    """Stands in for LiveFeed: read_ticks() returns the rows the feed holds right now."""

    def __init__(self, rows: list[Tick]) -> None:
        self.rows = rows

    def read_ticks(self):
        return types.SimpleNamespace(rows=list(self.rows))


class TickTableTests(unittest.TestCase):
    def test_first_sync_loads_the_window(self):
        table = TickTable()
        result = table.apply(ticks(1, 20))
        self.assertTrue(result.updated)
        self.assertEqual(len(result.new_ticks), 20)
        self.assertEqual(result.missed, 0)
        self.assertFalse(result.restarted)
        self.assertEqual(table.last_seq, 20)

    def test_identical_window_is_not_written_again(self):
        table = TickTable()
        table.apply(ticks(1, 20))
        result = table.apply(ticks(1, 20))
        self.assertFalse(result.updated)
        self.assertEqual(result.new_ticks, [])
        self.assertEqual(table.updates, 1)
        self.assertEqual(table.checks, 2)

    def test_new_ticks_push_out_the_oldest(self):
        table = TickTable()
        table.apply(ticks(1, 20))
        result = table.apply(ticks(4, 23))
        self.assertTrue(result.updated)
        self.assertEqual([t.seq for t in result.new_ticks], [21, 22, 23])
        self.assertEqual(result.missed, 0)
        self.assertEqual(table.rows[0].seq, 4)
        self.assertEqual(table.rows[-1].seq, 23)

    def test_same_sequence_with_different_values_is_updated(self):
        table = TickTable()
        table.apply(ticks(1, 20))
        corrected = ticks(1, 20)
        corrected[-1] = tk(20, bid=2660.0)
        result = table.apply(corrected)
        self.assertTrue(result.updated)
        self.assertEqual(result.new_ticks, [])
        self.assertEqual(table.rows[-1].bid, 2660.0)

    def test_ticks_that_left_the_window_are_reported_as_missed(self):
        table = TickTable()
        table.apply(ticks(1, 20))
        result = table.apply(ticks(40, 59))
        self.assertTrue(result.updated)
        self.assertEqual(result.missed, 19)          # ticks 21..39 came and went unseen
        self.assertEqual(len(result.new_ticks), 20)

    def test_publisher_restart_is_detected(self):
        table = TickTable()
        table.apply(ticks(100, 119))
        result = table.apply(ticks(1, 20))
        self.assertTrue(result.updated)
        self.assertTrue(result.restarted)
        self.assertEqual(result.missed, 0)

    def test_empty_feed_changes_nothing_until_ticks_arrive(self):
        table = TickTable()
        self.assertFalse(table.apply([]).updated)
        self.assertTrue(table.apply(ticks(1, 3)).updated)

    def test_feed_that_empties_counts_as_a_restart(self):
        table = TickTable()
        table.apply(ticks(1, 3))
        result = table.apply([])
        self.assertTrue(result.updated)
        self.assertTrue(result.restarted)
        self.assertEqual(table.rows, [])
        self.assertEqual(table.last_seq, 0)

    def test_sync_reads_the_feed(self):
        table = TickTable()
        feed = FakeFeed(ticks(1, 3))
        self.assertTrue(table.sync(feed).updated)
        self.assertFalse(table.sync(feed).updated)
        feed.rows = ticks(1, 4)
        result = table.sync(feed)
        self.assertTrue(result.updated)
        self.assertEqual([t.seq for t in result.new_ticks], [4])


if __name__ == "__main__":
    unittest.main()
