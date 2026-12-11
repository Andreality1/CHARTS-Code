"""Tests for feeder.py: the ingest rule, the hub it writes, and the wake-up signals readers wait on.

Run from the python folder:  python -m unittest -v
"""

from __future__ import annotations

import os
import random
import sys
import types
import unittest

import feeder
from live_feed import WAKE_SLOTS, FeedError, LiveFeed
from test_tick_ingest import FakeHistory, numbered_ticks

QUOTE = [2650.2, 2650.5, 0.0, 9.0, 1001.0, 0.0, 0.0, 30.0]
FORMING = [1_700_000_060.0, 2650.5, 2651.5, 2650.0, 2651.0, 4.0, 0.0, 30.0]


def as_row(t) -> dict:
    """A tick from FakeHistory as the fields copy_ticks_from returns."""
    msc, bid, ask, last, volume, flags, volume_real = t
    return {"time_msc": msc, "bid": bid, "ask": ask, "last": last, "volume": volume,
            "flags": flags, "volume_real": volume_real}


class IngestRuleTests(unittest.TestCase):
    def test_ingest_stores_each_tick_once_and_keeps_the_newest(self):
        for seed in range(60):
            rnd = random.Random(seed)
            n = rnd.randint(1, 200)
            history = FakeHistory(numbered_ticks(n, rnd=rnd, max_step=rnd.choice([0, 1, 3])))
            state = types.SimpleNamespace(ring=[], tick_seq=0, last_msc=0, stored_at_last=0,
                                          ticks=rnd.choice([1, 5, 20]))
            revealed = 0
            while revealed < n:
                history.reveal(rnd.randint(1, 30))
                revealed = history.visible
                since_ms = (state.last_msc // 1000 - 1) * 1000 if state.last_msc else 0
                feeder.ingest(state, [as_row(t) for t in history.copy_ticks(since_ms, 5000)])
                self.assertEqual(state.tick_seq, revealed, f"seed {seed}")
                first = max(1, revealed - state.ticks + 1)
                self.assertEqual([row[5] for row in state.ring],
                                 [float(v) for v in range(first, revealed + 1)], f"seed {seed}")


@unittest.skipUnless(sys.platform == "win32", "shared memory needs Windows")
class HubTests(unittest.TestCase):
    def setUp(self):
        self.name = f"Local\\MT5LIVE_TEST_HUB_{os.getpid()}"
        self.hub = feeder.Hub(self.name, "XAUUSDm", 3, 0.001, 1, 5, 4)

    def tearDown(self):
        self.hub.close()

    def test_published_values_are_read_back(self):
        hub = self.hub
        hub.ring = [[1.0, 1000.0, 2650.1, 2650.4, 0.0, 7.0, 0.0, 0.0],
                    [2.0, 1001.0, 2650.2, 2650.5, 0.0, 8.0, 0.0, 0.0]]
        hub.tick_seq = 2
        hub.set_ticks()
        hub.set_closed([[1_700_000_000.0, 2650.0, 2651.0, 2649.0, 2650.5, 10.0, 0.0, 30.0]])
        hub.publish(QUOTE, FORMING)
        with LiveFeed(self.name) as feed:
            bars = feed.read()
            ticks = feed.read_ticks()
        self.assertEqual(bars.symbol, "XAUUSDm")
        self.assertEqual(bars.digits, 3)
        self.assertEqual(bars.quote.bid, 2650.2)
        self.assertEqual(bars.forming.close, 2651.0)
        self.assertEqual([b.close for b in bars.closed], [2650.5])
        self.assertEqual([r.seq for r in ticks.rows], [1, 2])
        self.assertEqual(ticks.newest_seq, 2)
        self.assertEqual(ticks.publishes, 1)
        self.assertGreater(ticks.publish_ns, 0)

    def test_read_all_gives_the_quote_bars_and_ticks_from_one_copy(self):
        hub = self.hub
        hub.ring = [[1.0, 1000.0, 2650.1, 2650.4, 0.0, 7.0, 0.0, 0.0]]
        hub.tick_seq = 1
        hub.set_ticks()
        hub.set_closed([[1_700_000_000.0, 2650.0, 2651.0, 2649.0, 2650.5, 10.0, 0.0, 30.0]])
        hub.publish(QUOTE, FORMING)
        with LiveFeed(self.name) as feed:
            bars, ticks = feed.read_all()
        self.assertEqual([b.close for b in bars.closed], [2650.5])
        self.assertEqual(bars.quote.bid, 2650.2)
        self.assertEqual([r.seq for r in ticks.rows], [1])
        self.assertEqual(bars.publishes, ticks.publishes)
        self.assertGreater(ticks.publish_ns, 0)

    def test_a_second_writer_is_refused_while_the_first_is_publishing(self):
        self.hub.publish(QUOTE, FORMING)
        with self.assertRaises(RuntimeError):
            feeder.Hub(self.name, "XAUUSDm", 3, 0.001, 1, 5, 4)
        with LiveFeed(self.name) as feed:                 # the first writer's block is untouched
            self.assertEqual(feed.read().publishes, 1)

    def test_wake_signal_reaches_every_reader_once(self):
        with LiveFeed(self.name) as feed:
            first = feed.open_wake()
            second = feed.open_wake()
            self.assertNotEqual(first.slot, second.slot)
            self.assertFalse(first.wait(10))                  # nothing published yet
            self.hub.publish(QUOTE, FORMING)                  # rings every slot
            self.assertTrue(first.wait(1000))
            self.assertTrue(second.wait(1000))
            self.assertFalse(first.wait(10))                  # each signal is used once
            first.close()
            second.close()

    def test_all_wake_slots_in_use_is_reported(self):
        with LiveFeed(self.name) as feed:
            wakes = [feed.open_wake() for _ in range(WAKE_SLOTS)]
            with self.assertRaises(FeedError):
                feed.open_wake()
            for wake in wakes:
                wake.close()


if __name__ == "__main__":
    unittest.main()
