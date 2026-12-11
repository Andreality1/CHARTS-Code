"""Tests for live_feed.py.  Run from the python folder:

    python -m unittest -v

The byte-level tests always run. The shared-memory tests create a real named mapping,
the same way the MQL5 publisher does, and read it back (Windows only).
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys
import threading
import time
import unittest

from live_feed import (
    H_SEQ,
    FeedError,
    FeedNotRunning,
    LiveFeed,
    decode_feed,
    decode_ticks,
    encode_feed,
)
from tick_table import TickTable

T0 = 1_790_000_000             # bar open time of the first closed bar (a whole minute)
QUOTE = (2650.12, 2650.42, 0.0, 37.0, 1_790_000_000_250.0, 0.0, 0.0, 30.0)


def bar(i: int) -> tuple[float, ...]:
    """Eight doubles in the published order: time, open, high, low, close, tick_volume, real_volume, spread."""
    base = 2650.0 + i
    return (float(T0 + 60 * i), base, base + 1.5, base - 1.0, base + 0.5, float(10 + i), 0.0, 30.0)


def tick_row(seq: int) -> tuple[float, ...]:
    """One tick-table row: seq, time_msc, bid, ask, last, volume, flags, volume_real."""
    bid = 2650.0 + seq * 0.01
    return (float(seq), float(T0 * 1000 + seq * 100), bid, bid + 0.3, 0.0, float(seq), 0.0, 0.0)


CLOSED = [bar(0), bar(1), bar(2)]
FORMING = bar(3)
TICKS = [tick_row(1), tick_row(2), tick_row(3)]


def frame(publishes: int = 1, seq: int = 2, ticks=TICKS) -> bytes:
    """A complete block as the publisher writes it: 10 closed bars and room for 5 ticks."""
    return encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED,
                       publishes=publishes, seq=seq, tick_capacity=5, ticks=ticks)


class DecodeTests(unittest.TestCase):
    def test_round_trip_keeps_every_field(self):
        blob = encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED, publishes=7, published_utc=1234)
        snap = decode_feed(blob)
        self.assertEqual(snap.layout_version, 2)
        self.assertEqual(snap.symbol, "XAUUSD")
        self.assertEqual(snap.timeframe, 1)
        self.assertEqual(snap.digits, 2)
        self.assertEqual(snap.point, 0.01)
        self.assertTrue(snap.running)
        self.assertEqual(snap.publishes, 7)
        self.assertEqual(snap.published_utc, 1234)
        self.assertEqual(snap.capacity, 10)
        self.assertEqual(snap.quote.bid, 2650.12)
        self.assertEqual(snap.quote.ask, 2650.42)
        self.assertEqual(snap.quote.volume, 37)
        self.assertEqual(snap.quote.time_msc, 1_790_000_000_250)
        self.assertEqual(snap.quote.spread_points, 30)
        self.assertEqual(snap.forming.time, T0 + 180)
        self.assertEqual(snap.forming.tick_volume, 13)
        self.assertEqual([b.time for b in snap.closed], [T0, T0 + 60, T0 + 120])   # oldest first
        self.assertEqual(snap.closed[-1].close, 2652.5)

    def test_stopped_flag_and_empty_history(self):
        snap = decode_feed(encode_feed("GOLD", 1, 2, 0.01, 10, QUOTE, FORMING, [], running=False))
        self.assertFalse(snap.running)
        self.assertEqual(snap.symbol, "GOLD")
        self.assertEqual(snap.closed, [])

    def test_rejects_data_that_is_not_a_feed(self):
        blob = bytearray(encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED))
        struct.pack_into("<d", blob, 0, 123.0)              # wreck the magic
        with self.assertRaises(FeedError):
            decode_feed(bytes(blob))

    def test_rejects_unknown_layout_version(self):
        blob = bytearray(encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED))
        struct.pack_into("<d", blob, 1 * 8, 3.0)            # H_VERSION: a layout this reader does not know
        with self.assertRaises(FeedError):
            decode_feed(bytes(blob))

    def test_rejects_count_above_capacity(self):
        blob = bytearray(encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED))
        struct.pack_into("<d", blob, 10 * 8, 99.0)          # H_COUNT
        with self.assertRaises(FeedError):
            decode_feed(bytes(blob))

    def test_encoder_refuses_more_bars_than_capacity(self):
        with self.assertRaises(ValueError):
            encode_feed("XAUUSD", 1, 2, 0.01, 2, QUOTE, FORMING, CLOSED)

    def test_encoder_refuses_more_ticks_than_capacity(self):
        with self.assertRaises(ValueError):
            encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED, tick_capacity=2, ticks=TICKS)

    def test_tick_table_round_trip(self):
        ticks = decode_ticks(frame())
        self.assertEqual(ticks.symbol, "XAUUSD")
        self.assertEqual(ticks.digits, 2)
        self.assertEqual(ticks.capacity, 5)
        self.assertEqual(ticks.newest_seq, 3)
        self.assertEqual([t.seq for t in ticks.rows], [1, 2, 3])        # oldest first
        self.assertEqual(ticks.rows[-1].bid, 2650.0 + 3 * 0.01)
        self.assertEqual(ticks.rows[0].volume, 1)

    def test_empty_tick_table(self):
        ticks = decode_ticks(encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED))
        self.assertEqual(ticks.rows, [])
        self.assertEqual(ticks.newest_seq, 0)

    def test_bars_and_ticks_come_from_the_same_block(self):
        blob = frame()
        self.assertEqual(len(decode_feed(blob).closed), 3)
        self.assertEqual(len(decode_ticks(blob).rows), 3)

    def test_tick_count_above_capacity_is_rejected(self):
        blob = bytearray(frame())
        struct.pack_into("<d", blob, 20 * 8, 99.0)          # H_TICK_COUNT
        with self.assertRaises(FeedError):
            decode_ticks(bytes(blob))


@unittest.skipUnless(sys.platform == "win32", "shared memory test needs Windows")
class SharedMemoryTests(unittest.TestCase):
    def setUp(self):
        self.name = f"Local\\MT5LIVE_TEST_{os.getpid()}"
        self._handle = None
        self._view = None
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileMappingW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                           ctypes.c_uint32, ctypes.c_uint32, ctypes.c_wchar_p]
        k32.CreateFileMappingW.restype = ctypes.c_void_p
        k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                      ctypes.c_uint32, ctypes.c_size_t]
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k32.UnmapViewOfFile.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        self.k32 = k32

    def tearDown(self):
        if self._view:
            self.k32.UnmapViewOfFile(self._view)
        if self._handle:
            self.k32.CloseHandle(self._handle)

    def _publish(self, blob: bytes) -> None:
        """Create the named block the way LiveShmPublisher does, then fill it with blob."""
        handle = self.k32.CreateFileMappingW(ctypes.c_void_p(-1), None, 0x04, 0, len(blob), self.name)
        if not handle:
            raise OSError(ctypes.get_last_error(), "CreateFileMapping failed")
        view = self.k32.MapViewOfFile(handle, 0x000F001F, 0, 0, len(blob))
        if not view:
            raise OSError(ctypes.get_last_error(), "MapViewOfFile failed")
        self._handle, self._view = handle, view
        ctypes.memmove(view, blob, len(blob))

    def _torn_reads(self, make_frame, read) -> tuple[int, int]:
        """A writer follows the publisher's order (header odd, data, header even) while a reader copies.

        make_frame(k, seq) builds frame k; read(feed) returns the set of values the reader saw.
        Returns (consistent reads, torn reads).
        """
        self._publish(make_frame(0, 2))
        view = self._view
        stop = threading.Event()

        def writer():
            k = 1
            while not stop.is_set():
                even = make_frame(k, 2 * k + 2)
                odd_header = bytearray(even[:192])
                struct.pack_into("<d", odd_header, H_SEQ * 8, float(2 * k + 1))
                ctypes.memmove(view, bytes(odd_header), 192)              # 1. header with odd seq
                ctypes.memmove(view + 256, even[256:], len(even) - 256)  # 2. live, forming, closed bars, ticks
                ctypes.memmove(view, even[:192], 192)                     # 3. header with even seq, last
                k += 1

        thread = threading.Thread(target=writer, daemon=True)
        thread.start()
        good = torn = 0
        try:
            with LiveFeed(self.name) as feed:
                deadline = time.time() + 0.5
                while time.time() < deadline:
                    try:
                        values = read(feed)
                    except FeedError:
                        continue
                    if len(values) == 1:          # every value in one frame is the same number
                        good += 1
                    else:
                        torn += 1
        finally:
            stop.set()
            thread.join()
        return good, torn

    def test_reader_gets_the_published_snapshot(self):
        self._publish(encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED, publishes=3))
        with LiveFeed(self.name) as feed:
            snap = feed.read()
        self.assertEqual(snap.symbol, "XAUUSD")
        self.assertEqual(snap.publishes, 3)
        self.assertEqual(snap.quote.bid, 2650.12)
        self.assertEqual(len(snap.closed), 3)

    def test_reader_sees_a_newer_write(self):
        self._publish(encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED, publishes=1))
        with LiveFeed(self.name) as feed:
            self.assertEqual(feed.read().publishes, 1)
            newer = encode_feed("XAUUSD", 1, 2, 0.01, 10, (2651.0,) + QUOTE[1:], FORMING, CLOSED,
                                publishes=2, seq=4)
            ctypes.memmove(self._view, newer, len(newer))   # the publisher's next write
            snap = feed.read()
        self.assertEqual(snap.publishes, 2)
        self.assertEqual(snap.quote.bid, 2651.0)

    def test_busy_writer_is_never_returned(self):
        self._publish(encode_feed("XAUUSD", 1, 2, 0.01, 10, QUOTE, FORMING, CLOSED, seq=3))   # odd = writing
        with LiveFeed(self.name) as feed:
            with self.assertRaises(FeedError):
                feed.read(attempts=5)

    def test_missing_publisher_is_reported(self):
        self.name = f"Local\\MT5LIVE_NOBODY_{os.getpid()}"
        with self.assertRaises(FeedNotRunning):
            LiveFeed(self.name)

    def test_reader_never_returns_a_torn_snapshot(self):
        def make_frame(k: int, seq: int) -> bytes:
            # every value in frame k equals k, so a copy that mixes two frames shows up immediately
            return encode_feed("XAUUSD", 1, 2, 0.01, 10, (float(k),) * 8, (float(k),) * 8,
                               [(float(k),) * 8] * 3, publishes=k, seq=seq)

        def read(feed):
            snap = feed.read(attempts=100000)
            return {snap.quote.bid, snap.quote.ask, snap.forming.close,
                    snap.closed[0].close, snap.closed[-1].close, float(snap.publishes)}

        good, torn = self._torn_reads(make_frame, read)
        self.assertEqual(torn, 0)
        self.assertGreater(good, 0)

    def test_tick_table_is_read_from_shared_memory(self):
        self._publish(frame())
        with LiveFeed(self.name) as feed:
            ticks = feed.read_ticks()
        self.assertEqual([t.seq for t in ticks.rows], [1, 2, 3])
        self.assertEqual(ticks.newest_seq, 3)

    def test_table_updates_only_when_the_ticks_change(self):
        self._publish(frame(publishes=1))
        table = TickTable()
        with LiveFeed(self.name) as feed:
            first = table.sync(feed)
            self.assertTrue(first.updated)
            self.assertEqual(len(first.new_ticks), 3)

            blob = frame(publishes=2, seq=4)                    # heartbeat only: the same ticks
            ctypes.memmove(self._view, blob, len(blob))
            self.assertFalse(table.sync(feed).updated)

            blob = frame(publishes=3, seq=6, ticks=TICKS + [tick_row(4)])   # tick 4 arrives
            ctypes.memmove(self._view, blob, len(blob))
            changed = table.sync(feed)
        self.assertTrue(changed.updated)
        self.assertEqual([t.seq for t in changed.new_ticks], [4])

    def test_reader_never_returns_a_torn_tick_table(self):
        def make_frame(k: int, seq: int) -> bytes:
            return encode_feed("XAUUSD", 1, 2, 0.01, 10, (float(k),) * 8, (float(k),) * 8,
                               [(float(k),) * 8] * 3, publishes=k, seq=seq,
                               tick_capacity=3, ticks=[(float(k),) * 8] * 3)

        def read(feed):
            ticks = feed.read_ticks(attempts=100000)
            values = {float(ticks.publishes), float(ticks.newest_seq)}
            for row in ticks.rows:
                values.update((float(row.seq), row.bid))
            return values

        good, torn = self._torn_reads(make_frame, read)
        self.assertEqual(torn, 0)
        self.assertGreater(good, 0)


if __name__ == "__main__":
    unittest.main()
