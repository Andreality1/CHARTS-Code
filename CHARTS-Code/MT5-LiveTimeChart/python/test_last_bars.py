"""Tests for decode_feed(last_bars=...): a reader can decode only the newest bars it needs.

Run from the python folder:  python -m unittest -v
"""

from __future__ import annotations

import unittest

from live_feed import decode_feed, encode_feed


def block(n: int) -> bytes:
    """A feed with n closed bars, laid out the way feeder.py lays it out."""
    closed = [[1_700_000_000.0 + 60 * i, 2650.0 + i, 2650.6 + i, 2649.8 + i, 2650.4 + i, 10.0 + i, 0.0, 30.0]
              for i in range(n)]
    quote = [2650.2, 2650.5, 0.0, 9.0, 1001.0, 0.0, 0.0, 30.0]
    forming = [1_700_000_000.0 + 60 * n, 2650.5, 2651.5, 2650.0, 2651.0, 4.0, 0.0, 30.0]
    return encode_feed("XAUUSDm", 1, 3, 0.001, 500, quote, forming, closed, publishes=5, seq=2)


class LastBarsTests(unittest.TestCase):
    def test_every_bar_is_decoded_by_default(self):
        self.assertEqual(len(decode_feed(block(12)).closed), 12)

    def test_only_the_newest_bars_are_decoded_when_asked(self):
        snap = decode_feed(block(12), last_bars=3)
        self.assertEqual([b.time for b in snap.closed], [1_700_000_000 + 60 * i for i in (9, 10, 11)])
        self.assertEqual(snap.closed[-1].close, 2650.4 + 11)           # the newest bar, unchanged

    def test_asking_for_more_than_the_block_holds_gives_all_of_them(self):
        self.assertEqual(len(decode_feed(block(4), last_bars=100).closed), 4)

    def test_zero_gives_no_bars_and_the_quote_and_forming_bar_are_still_there(self):
        snap = decode_feed(block(4), last_bars=0)
        self.assertEqual(snap.closed, [])
        self.assertEqual(snap.quote.bid, 2650.2)
        self.assertEqual(snap.forming.close, 2651.0)


if __name__ == "__main__":
    unittest.main()
