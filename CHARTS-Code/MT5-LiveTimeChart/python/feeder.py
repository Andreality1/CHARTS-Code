r"""Writer for the live MT5 feed: pulls one symbol and timeframe from the running terminal and publishes
it into shared memory (layout v2), where every chart program reads it.

    python feeder.py                                  # XAUUSDm, M1, runs until Ctrl+C
    python feeder.py --symbol XAUUSDm --tf M5 --seconds 60

The feeder only reads from MT5 (data calls, no orders). It checks MT5 every --poll-us microseconds
(100 by default), because the MetaTrader5 package has no tick callback. Readers never poll: after every
publish the feeder rings each reader's wake-up event (see live_feed.Wake).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import struct
import sys
import time

import MetaTrader5 as mt5

import live_feed as lf

PAGE_READWRITE = 0x04
FILE_MAP_ALL_ACCESS = 0x000F001F
ERROR_ALREADY_EXISTS = 183
LIVE_WINDOW_S = 5.0         # a block written less than this long ago still has a live feeder
ZERO8 = (0.0,) * 8

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileMappingW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                    ctypes.c_uint32, ctypes.c_wchar_p]
_k32.CreateFileMappingW.restype = ctypes.c_void_p
_k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                               ctypes.c_size_t]
_k32.MapViewOfFile.restype = ctypes.c_void_p
_k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
_k32.UnmapViewOfFile.restype = ctypes.c_int
_k32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
_k32.CreateEventW.restype = ctypes.c_void_p
_k32.SetEvent.argtypes = [ctypes.c_void_p]
_k32.SetEvent.restype = ctypes.c_int
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.restype = ctypes.c_int


class Hub:
    """The shared-memory block for one symbol and timeframe, plus one wake-up event per reader slot."""

    def __init__(self, name: str, symbol: str, digits: int, point: float, tf: int, bars: int, ticks: int):
        self.name = name
        self.bars = bars
        self.ticks = ticks
        self.tick_off = lf.CLOSED_OFFSET + bars * lf.BAR_BYTES
        self.blob = bytearray(lf.encode_feed(symbol, tf, digits, point, bars, ZERO8, ZERO8, [],
                                             publishes=0, seq=0, tick_capacity=ticks, ticks=[]))
        self.size = len(self.blob)
        self.handle = _k32.CreateFileMappingW(ctypes.c_void_p(-1), None, PAGE_READWRITE, 0, self.size, name)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), f"CreateFileMapping failed for {name}")
        existed = ctypes.get_last_error() == ERROR_ALREADY_EXISTS      # the block is already open elsewhere
        self.view = _k32.MapViewOfFile(self.handle, FILE_MAP_ALL_ACCESS, 0, 0, self.size)
        if not self.view:
            err = ctypes.get_last_error()
            _k32.CloseHandle(self.handle)
            raise OSError(err, f"MapViewOfFile failed for {name}")
        if existed:
            self._refuse_if_live(name)
        ctypes.memmove(self.view, bytes(self.blob), self.size)      # first full copy: header, name, empty tables
        self.hdr = (ctypes.c_char * 192).from_buffer(self.blob)                 # header, shared with blob
        self.rest = (ctypes.c_char * (self.size - 256)).from_buffer(self.blob, 256)
        # one auto-reset event per reader slot: a reader waiting on it wakes once per publish
        self.bells = [_k32.CreateEventW(None, 0, 0, f"{name}_WAKE_{k}") for k in range(lf.WAKE_SLOTS)]
        if not all(self.bells):
            raise OSError(ctypes.get_last_error(), f"CreateEvent failed for {name}")
        self.publishes = 0
        self.ring: list[list[float]] = []
        self.tick_seq = 0
        self.last_msc = 0
        self.stored_at_last = 0

    def _refuse_if_live(self, name: str) -> None:
        """Two writers on one block corrupt it, so refuse while another feeder has written recently."""
        head = struct.unpack_from(f"<{lf.NUM_SLOTS}d", ctypes.string_at(self.view, lf.NUM_SLOTS * 8))
        age = time.time() - head[lf.H_PUB_UTC]
        if head[lf.H_MAGIC] == float(lf.MAGIC) and head[lf.H_STATUS] == 1.0 and age <= LIVE_WINDOW_S:
            _k32.UnmapViewOfFile(self.view)
            _k32.CloseHandle(self.handle)
            raise RuntimeError(f"{name} is already being written by another feeder (its last write was "
                               f"{age:.1f} s ago). Stop that feeder first.")

    def set_ticks(self) -> None:
        rows = self.ring[-self.ticks:]
        flat = [v for row in rows for v in row]
        if flat:
            struct.pack_into(f"<{len(flat)}d", self.blob, self.tick_off, *flat)
        struct.pack_into("<d", self.blob, lf.H_TICK_COUNT * 8, float(len(rows)))
        struct.pack_into("<d", self.blob, lf.H_TICK_TOTAL * 8, float(self.tick_seq))

    def set_closed(self, rows) -> None:
        rows = rows[-self.bars:]
        flat = [float(v) for row in rows for v in row]
        if flat:
            struct.pack_into(f"<{len(flat)}d", self.blob, lf.CLOSED_OFFSET, *flat)
        struct.pack_into("<d", self.blob, lf.H_COUNT * 8, float(len(rows)))
        if rows:
            struct.pack_into("<d", self.blob, lf.H_LAST_BAR * 8, float(rows[-1][0]))

    def publish(self, quote, forming, status: float = 1.0) -> None:
        """One write, in the order the readers expect: header with an odd seq, data, header with an even seq."""
        self.publishes += 1
        n = self.publishes
        struct.pack_into("<d", self.blob, lf.H_STATUS * 8, status)
        struct.pack_into("<d", self.blob, lf.H_PUBLISHES * 8, float(n))
        struct.pack_into("<d", self.blob, lf.H_PUB_UTC * 8, float(int(time.time())))
        struct.pack_into("<d", self.blob, lf.H_PUBLISH_NS * 8, float(time.perf_counter_ns()))
        struct.pack_into("<d", self.blob, lf.H_SEQ * 8, float(2 * n + 1))
        ctypes.memmove(self.view, self.hdr, 192)
        struct.pack_into("<8d", self.blob, lf.LIVE_OFFSET, *quote)
        struct.pack_into("<8d", self.blob, lf.FORMING_OFFSET, *forming)
        ctypes.memmove(self.view + 256, self.rest, self.size - 256)
        struct.pack_into("<d", self.blob, lf.H_SEQ * 8, float(2 * n + 2))
        ctypes.memmove(self.view, self.hdr, 192)
        for bell in self.bells:
            _k32.SetEvent(bell)

    def close(self) -> None:
        for bell in self.bells:
            _k32.CloseHandle(bell)
        _k32.UnmapViewOfFile(self.view)
        _k32.CloseHandle(self.handle)


def ingest(hub, rows) -> bool:
    """The same rule as IngestTicks() in the EA: each tick once, in order, skipping repeats of a millisecond."""
    skip = hub.stored_at_last
    added = False
    for x in rows:
        msc = int(x["time_msc"])
        if msc < hub.last_msc:
            continue
        if msc == hub.last_msc and skip > 0:
            skip -= 1
            continue
        if msc != hub.last_msc:
            hub.last_msc = msc
            hub.stored_at_last = 0
            skip = 0
        hub.stored_at_last += 1
        hub.tick_seq += 1
        hub.ring.append([float(hub.tick_seq), float(msc), float(x["bid"]), float(x["ask"]),
                         float(x["last"]), float(x["volume"]), float(x["flags"]), float(x["volume_real"])])
        added = True
    del hub.ring[:-hub.ticks]
    return added


def bar_row(r) -> list[float]:
    return [float(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
            float(r["tick_volume"]), float(r["real_volume"]), float(r["spread"])]


def fetch_forming(symbol: str, tf: int):
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, 1)
    return bar_row(rates[0]) if rates is not None and len(rates) else None


def fetch_closed(symbol: str, tf: int, bars: int):
    rates = mt5.copy_rates_from_pos(symbol, tf, 1, bars)
    if rates is None:
        return None
    return sorted((bar_row(r) for r in rates), key=lambda row: row[0])


def quote_row(tick, spread: float) -> list[float]:
    return [float(tick.bid), float(tick.ask), float(tick.last), float(tick.volume), float(tick.time_msc),
            float(tick.flags), float(tick.volume_real), float(spread)]


def run(args: argparse.Namespace) -> int:
    if not mt5.initialize():
        print(json.dumps({"error": f"cannot reach the MT5 terminal: {mt5.last_error()}"}), flush=True)
        return 1
    hub = None
    try:
        symbol, tf_name = args.symbol, args.tf.upper()
        info = mt5.symbol_info(symbol)
        if info is None:
            print(json.dumps({"error": f"{symbol} is not known to the terminal"}), flush=True)
            return 2
        if not info.visible:
            mt5.symbol_select(symbol, True)
        tf = getattr(mt5, f"TIMEFRAME_{tf_name}", None)
        tick = mt5.symbol_info_tick(symbol)
        if tf is None or tick is None:
            print(json.dumps({"error": f"no timeframe {tf_name} or no tick yet for {symbol}"}), flush=True)
            return 2
        try:
            hub = Hub(f"Local\\MT5LIVE_{symbol}_{tf_name}", symbol, info.digits, info.point, tf,
                      args.bars, max(1, args.ticks))
        except RuntimeError as exc:
            print(json.dumps({"error": str(exc)}), flush=True)
            return 3

        # start-up: the last minute of ticks (as the EA does), the closed bars and the forming bar
        rows = mt5.copy_ticks_from(symbol, tick.time - 60, 5000, mt5.COPY_TICKS_ALL)
        if rows is not None:
            ingest(hub, rows)
        hub.set_ticks()
        closed = fetch_closed(symbol, tf, args.bars)
        if closed is not None:
            hub.set_closed(closed)
        forming = fetch_forming(symbol, tf) or list(ZERO8)
        bar_time = forming[0]
        quote = quote_row(tick, forming[7])
        last_sig = (tick.time_msc, tick.bid, tick.ask)
        hub.publish(quote, forming)
        print(f"feeder running: {symbol} {tf_name} -> {hub.name}", file=sys.stderr, flush=True)

        period_ns = int(args.poll_us * 1000)
        end = time.time() + args.seconds if args.seconds > 0 else float("inf")
        last_beat = time.time()
        try:
            while time.time() < end:
                tick = mt5.symbol_info_tick(symbol)
                changed = False
                if tick is not None and (tick.time_msc, tick.bid, tick.ask) != last_sig:
                    last_sig = (tick.time_msc, tick.bid, tick.ask)
                    since = hub.last_msc // 1000 - 1 if hub.last_msc else tick.time - 60
                    rows = mt5.copy_ticks_from(symbol, since, 5000, mt5.COPY_TICKS_ALL)
                    if rows is not None and ingest(hub, rows):
                        hub.set_ticks()
                    changed = True
                now = time.time()
                if changed or now - last_beat >= 1.0:
                    last_beat = now
                    forming = fetch_forming(symbol, tf) or forming
                    if forming[0] != bar_time:                 # a bar opened, so the previous one closed
                        bar_time = forming[0]
                        closed = fetch_closed(symbol, tf, args.bars)
                        if closed is not None:
                            hub.set_closed(closed)
                    if tick is not None:
                        quote = quote_row(tick, forming[7])
                    hub.publish(quote, forming)
                next_poll = time.perf_counter_ns() + period_ns
                while time.perf_counter_ns() < next_poll:
                    pass
        except KeyboardInterrupt:
            pass
        finally:
            hub.publish(quote, forming, status=0.0)           # readers see that the feeder stopped
        print(json.dumps({"role": "feeder", "symbol": symbol, "tf": tf_name, "publishes": hub.publishes,
                          "last_tick_seq": hub.tick_seq}), flush=True)
        return 0
    finally:
        if hub is not None:
            hub.close()
        mt5.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish one symbol and timeframe from MT5 into shared memory.")
    parser.add_argument("--symbol", default="XAUUSDm", help="symbol as the broker names it (default: %(default)s)")
    parser.add_argument("--tf", default="M1", help="timeframe: M1, M5, H1, ... (default: %(default)s)")
    parser.add_argument("--bars", type=int, default=500, help="closed bars kept (default: %(default)s)")
    parser.add_argument("--ticks", type=int, default=20, help="ticks kept in the tick table (default: %(default)s)")
    parser.add_argument("--poll-us", type=float, default=100.0,
                        help="MT5 check period in microseconds (default: %(default)s)")
    parser.add_argument("--seconds", type=float, default=0.0, help="stop after this many seconds (0 = until Ctrl+C)")
    return run(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
