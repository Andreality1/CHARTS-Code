r"""Reader for the live MT5 feed written by feeder.py (layout v2).

The writer keeps one named Windows shared-memory block per symbol and timeframe, for example
Local\MT5LIVE_XAUUSDm_M1. Any program in the same Windows session can read it. Nothing is written to disk.

Layout (every number is a little-endian float64 = 8 bytes; see README.md):
    bytes 0..191     24 numeric header slots (the H_* constants below)
    bytes 192..255   symbol name, ASCII, NUL padded
    bytes 256..319   live quote   [bid, ask, last, volume, time_msc, flags, volume_real, spread_points]
    bytes 320..383   forming bar  [time, open, high, low, close, tick_volume, real_volume, spread]
    bytes 384..      closed bars  capacity x 8 doubles, oldest first; H_COUNT of them are valid
    after the bars   tick table   tick_capacity x 8 doubles, oldest first; H_TICK_COUNT rows are valid
                                  row = [seq, time_msc, bid, ask, last, volume, flags, volume_real]

Consistency is a seqlock: the writer sets H_SEQ to an odd value while it writes and to an even value
when it is done. A reader copies the block and keeps the copy only if H_SEQ was even and the same
before and after the copy.

Waiting without polling: after every publish the writer rings one auto-reset event per reader slot,
named <block>_WAKE_<n>. A reader claims a free slot with open_wake() and calls Wake.wait(). It sleeps
until the writer publishes, so it never has to check in a loop.
"""

from __future__ import annotations

import ctypes
import struct
import sys
import time
from dataclasses import dataclass
from typing import NamedTuple, Sequence

MAGIC = 0x4D54354C          # "MT5L" in the header's first slot
LAYOUT_VERSION = 2

NUM_SLOTS = 24
HEADER_BYTES = 256
NAME_OFFSET = 192
NAME_BYTES = 64
LIVE_OFFSET = 256
FORMING_OFFSET = 320
CLOSED_OFFSET = 384
BAR_BYTES = 64
TICK_BYTES = 64

H_MAGIC = 0
H_VERSION = 1
H_TOTAL = 2          # total bytes of the block
H_HDR_BYTES = 3
H_SEQ = 4            # seqlock counter
H_STATUS = 5         # 1 = running, 0 = stopped cleanly
H_TF = 6             # ENUM_TIMEFRAMES value
H_DIGITS = 7
H_POINT = 8
H_CAP = 9            # closed-bar capacity
H_COUNT = 10         # closed bars valid now
H_LIVE_OFF = 11
H_FORM_OFF = 12
H_CLOSED_OFF = 13
H_BAR_BYTES = 14
H_PUBLISHES = 15     # number of writes (data plus heartbeats)
H_PUB_UTC = 16       # UTC seconds of the last write
H_LAST_BAR = 17      # open time of the newest closed bar
H_TICK_OFF = 18      # byte offset of the tick table
H_TICK_CAP = 19      # tick-table capacity in rows
H_TICK_COUNT = 20    # tick rows valid now
H_TICK_TOTAL = 21    # seq of the newest tick the publisher has stored
H_TICK_BYTES = 22    # bytes per tick row
H_PUBLISH_NS = 23    # monotonic clock (perf_counter_ns) at the last publish, for delay checks on this PC

SYNCHRONIZE = 0x00100000
WAKE_SLOTS = 16                 # reader slots: the writer rings every slot after each publish
ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0 = 0


class FeedError(RuntimeError):
    """The feed exists but cannot be read: not a feed, unknown layout, or a writer that never settles."""


class FeedNotRunning(FeedError):
    """Nothing has created this shared-memory name, so the writer is not running."""


class Bar(NamedTuple):
    time: int            # bar open time, broker server clock, seconds since 1970
    open: float
    high: float
    low: float
    close: float
    tick_volume: int
    real_volume: int
    spread: int          # points


class Quote(NamedTuple):
    bid: float
    ask: float
    last: float
    volume: int
    time_msc: int        # last tick, broker server clock, milliseconds since 1970
    flags: int
    volume_real: float
    spread_points: int


class Tick(NamedTuple):
    seq: int             # position in the writer's run: 1, 2, 3, ...
    time_msc: int        # tick time, broker server clock, milliseconds since 1970
    bid: float
    ask: float
    last: float
    volume: int
    flags: int
    volume_real: float


@dataclass(frozen=True)
class Snapshot:
    layout_version: int
    symbol: str
    timeframe: int       # ENUM_TIMEFRAMES value: 1 = M1, 5 = M5, 16385 = H1, 16408 = D1
    digits: int
    point: float
    running: bool        # False after the writer stopped cleanly
    publishes: int       # writes so far, heartbeats included
    published_utc: int   # UTC seconds of the last write
    capacity: int
    quote: Quote
    forming: Bar         # the bar that is still open
    closed: list[Bar]    # closed bars, oldest first; closed[-1] is the newest


@dataclass(frozen=True)
class TickSnapshot:
    symbol: str
    digits: int
    running: bool
    publishes: int
    published_utc: int
    capacity: int        # rows the writer keeps
    newest_seq: int      # seq of the newest tick the writer has stored (0 = none yet)
    rows: list[Tick]     # oldest first; rows[-1] is the newest tick
    publish_ns: int      # monotonic time of the last publish (same clock on this PC)


def _bar(v: Sequence[float]) -> Bar:
    return Bar(int(v[0]), v[1], v[2], v[3], v[4], int(v[5]), int(v[6]), int(v[7]))


def _quote(v: Sequence[float]) -> Quote:
    return Quote(v[0], v[1], v[2], int(v[3]), int(v[4]), int(v[5]), v[6], int(v[7]))


def _tick(v: Sequence[float]) -> Tick:
    return Tick(int(v[0]), int(v[1]), v[2], v[3], v[4], int(v[5]), int(v[6]), v[7])


def _header(blob: bytes) -> tuple[float, ...]:
    return struct.unpack_from(f"<{NUM_SLOTS}d", blob, 0)


def _header_of(blob: bytes) -> tuple[float, ...]:
    """Check the magic and the layout version, then return the numeric header slots."""
    if len(blob) < CLOSED_OFFSET:
        raise FeedError("feed block is shorter than its header")
    h = _header(blob)
    if int(h[H_MAGIC]) != MAGIC:
        raise FeedError("shared memory does not hold an MT5 live feed (bad magic)")
    version = int(h[H_VERSION])
    if version != LAYOUT_VERSION:
        raise FeedError(f"layout version {version} is not supported (this reader reads {LAYOUT_VERSION})")
    return h


def _symbol(blob: bytes) -> str:
    return blob[NAME_OFFSET:NAME_OFFSET + NAME_BYTES].split(b"\0", 1)[0].decode("ascii", "replace")


def decode_feed(blob: bytes, last_bars: int | None = None) -> Snapshot:
    """Turn one complete copy of the block into a Snapshot. Raises FeedError if it is not a valid feed.

    last_bars: decode only the newest this many closed bars (None = every bar the block holds). Decoding every
    bar costs time on each write, so a reader that needs only the newest bars can ask for fewer. The block
    itself is not changed by this.
    """
    h = _header_of(blob)
    try:
        capacity = int(h[H_CAP])
        count = int(h[H_COUNT])
        live_off = int(h[H_LIVE_OFF])
        form_off = int(h[H_FORM_OFF])
        closed_off = int(h[H_CLOSED_OFF])
        if not 0 <= count <= capacity or closed_off + capacity * BAR_BYTES > len(blob):
            raise FeedError("feed header is inconsistent")
        quote = _quote(struct.unpack_from("<8d", blob, live_off))
        forming = _bar(struct.unpack_from("<8d", blob, form_off))
        first = 0 if last_bars is None else max(0, count - max(0, last_bars))
        flat = struct.unpack_from(f"<{(count - first) * 8}d", blob, closed_off + first * BAR_BYTES)
    except struct.error as exc:
        raise FeedError(f"feed header points outside the block: {exc}") from exc
    closed = [_bar(flat[i:i + 8]) for i in range(0, len(flat), 8)]
    return Snapshot(
        layout_version=int(h[H_VERSION]),
        symbol=_symbol(blob),
        timeframe=int(h[H_TF]),
        digits=int(h[H_DIGITS]),
        point=h[H_POINT],
        running=h[H_STATUS] == 1.0,
        publishes=int(h[H_PUBLISHES]),
        published_utc=int(h[H_PUB_UTC]),
        capacity=capacity,
        quote=quote,
        forming=forming,
        closed=closed,
    )


def decode_ticks(blob: bytes) -> TickSnapshot:
    """Turn one complete copy of the block into the tick table. Raises FeedError if it is not valid."""
    h = _header_of(blob)
    try:
        capacity = int(h[H_TICK_CAP])
        count = int(h[H_TICK_COUNT])
        tick_off = int(h[H_TICK_OFF])
        if not 0 <= count <= capacity or tick_off + capacity * TICK_BYTES > len(blob):
            raise FeedError("tick table header is inconsistent")
        flat = struct.unpack_from(f"<{count * 8}d", blob, tick_off)
    except struct.error as exc:
        raise FeedError(f"tick table points outside the block: {exc}") from exc
    rows = [_tick(flat[i:i + 8]) for i in range(0, len(flat), 8)]
    return TickSnapshot(
        symbol=_symbol(blob),
        digits=int(h[H_DIGITS]),
        running=h[H_STATUS] == 1.0,
        publishes=int(h[H_PUBLISHES]),
        published_utc=int(h[H_PUB_UTC]),
        capacity=capacity,
        newest_seq=int(h[H_TICK_TOTAL]),
        rows=rows,
        publish_ns=int(h[H_PUBLISH_NS]),
    )


def encode_feed(
    symbol: str,
    timeframe: int,
    digits: int,
    point: float,
    capacity: int,
    quote: Sequence[float],
    forming: Sequence[float],
    closed: Sequence[Sequence[float]],
    *,
    publishes: int = 1,
    published_utc: int = 0,
    running: bool = True,
    seq: int = 2,
    tick_capacity: int = 0,
    ticks: Sequence[Sequence[float]] = (),
) -> bytes:
    """Build a block laid out exactly like the feeder does (for tests and simulations)."""
    if len(closed) > capacity:
        raise ValueError("more closed bars than capacity")
    if len(ticks) > tick_capacity:
        raise ValueError("more ticks than tick_capacity")
    tick_off = CLOSED_OFFSET + capacity * BAR_BYTES
    size = tick_off + tick_capacity * TICK_BYTES
    buf = bytearray(size)
    slots = [0.0] * NUM_SLOTS
    slots[H_MAGIC] = float(MAGIC)
    slots[H_VERSION] = float(LAYOUT_VERSION)
    slots[H_TOTAL] = float(size)
    slots[H_HDR_BYTES] = float(HEADER_BYTES)
    slots[H_SEQ] = float(seq)
    slots[H_STATUS] = 1.0 if running else 0.0
    slots[H_TF] = float(timeframe)
    slots[H_DIGITS] = float(digits)
    slots[H_POINT] = float(point)
    slots[H_CAP] = float(capacity)
    slots[H_COUNT] = float(len(closed))
    slots[H_LIVE_OFF] = float(LIVE_OFFSET)
    slots[H_FORM_OFF] = float(FORMING_OFFSET)
    slots[H_CLOSED_OFF] = float(CLOSED_OFFSET)
    slots[H_BAR_BYTES] = float(BAR_BYTES)
    slots[H_PUBLISHES] = float(publishes)
    slots[H_PUB_UTC] = float(published_utc)
    slots[H_LAST_BAR] = float(closed[-1][0]) if closed else 0.0
    slots[H_TICK_OFF] = float(tick_off)
    slots[H_TICK_CAP] = float(tick_capacity)
    slots[H_TICK_COUNT] = float(len(ticks))
    slots[H_TICK_TOTAL] = float(ticks[-1][0]) if ticks else 0.0
    slots[H_TICK_BYTES] = float(TICK_BYTES)
    struct.pack_into(f"<{NUM_SLOTS}d", buf, 0, *slots)
    name = symbol.encode("ascii")[: NAME_BYTES - 1]
    buf[NAME_OFFSET:NAME_OFFSET + len(name)] = name
    struct.pack_into("<8d", buf, LIVE_OFFSET, *(float(v) for v in quote))
    struct.pack_into("<8d", buf, FORMING_OFFSET, *(float(v) for v in forming))
    flat = [float(v) for bar in closed for v in bar]
    if flat:
        struct.pack_into(f"<{len(flat)}d", buf, CLOSED_OFFSET, *flat)
    flat_ticks = [float(v) for row in ticks for v in row]
    if flat_ticks:
        struct.pack_into(f"<{len(flat_ticks)}d", buf, tick_off, *flat_ticks)
    return bytes(buf)


if sys.platform == "win32":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _FILE_MAP_READ = 0x0004
    _k32.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    _k32.OpenFileMappingW.restype = ctypes.c_void_p
    _k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t]
    _k32.MapViewOfFile.restype = ctypes.c_void_p
    _k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    _k32.UnmapViewOfFile.restype = ctypes.c_int
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]
    _k32.CloseHandle.restype = ctypes.c_int
    _k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    _k32.CreateMutexW.restype = ctypes.c_void_p
    _k32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    _k32.OpenEventW.restype = ctypes.c_void_p
    _k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _k32.WaitForSingleObject.restype = ctypes.c_uint32


class Wake:
    """A reader's wake-up signal. wait() sleeps until the writer publishes, or until the timeout."""

    def __init__(self, slot: int, claim: int, event: int) -> None:
        self.slot = slot
        self._claim = claim
        self._event = event

    def wait(self, timeout_ms: int = 500) -> bool:
        """True when the writer rang the signal; False when the timeout passed first."""
        return _k32.WaitForSingleObject(self._event, timeout_ms) == WAIT_OBJECT_0

    def close(self) -> None:
        if self._event:
            _k32.CloseHandle(self._event)
            self._event = 0
        if self._claim:
            _k32.CloseHandle(self._claim)
            self._claim = 0


class LiveFeed:
    """Read-only handle on one feed. Use it as a context manager, or call close() when done."""

    def __init__(self, name: str) -> None:
        if sys.platform != "win32":
            raise FeedError("the live feed is Windows shared memory, so the reader must run on Windows")
        self.name = name
        self._handle: int | None = None
        self._view: int | None = None
        # OpenFileMappingW never creates anything, so a reader cannot clash with the writer.
        handle = _k32.OpenFileMappingW(_FILE_MAP_READ, 0, name)
        if not handle:
            raise FeedNotRunning(
                f"no publisher named {name}. Start feeder.py for this symbol and timeframe, "
                "and check that the name matches."
            )
        self._handle = handle
        view = _k32.MapViewOfFile(handle, _FILE_MAP_READ, 0, 0, 0)     # 0 bytes = the whole block
        if not view:
            err = ctypes.get_last_error()
            self.close()
            raise OSError(err, f"MapViewOfFile failed for {name}")
        self._view = view
        head = _header(ctypes.string_at(view, NUM_SLOTS * 8))
        if int(head[H_MAGIC]) != MAGIC:
            self.close()
            raise FeedError(f"{name} exists but has no feed header yet (is the publisher starting?)")
        self._total = int(head[H_TOTAL])

    def _seq(self) -> int:
        return int(struct.unpack("<d", ctypes.string_at(self._view + H_SEQ * 8, 8))[0])

    def _stable_copy(self, attempts: int) -> bytes:
        """Copy the whole block, retrying while the writer is writing or wrote during the copy."""
        for _ in range(attempts):
            before = self._seq()
            if before % 2:                      # odd: the writer is writing right now
                time.sleep(0.0001)
                continue
            blob = ctypes.string_at(self._view, self._total)
            if self._seq() == before:           # unchanged during the copy, so the copy is consistent
                return blob
        raise FeedError("the publisher kept writing; no stable copy was read in time")

    def open_wake(self) -> Wake:
        """Claim a free wake-up slot for this reader. The writer rings every slot after each publish."""
        for slot in range(WAKE_SLOTS):
            claim = _k32.CreateMutexW(None, 0, f"{self.name}_CLAIM_{slot}")
            if not claim:
                raise OSError(ctypes.get_last_error(), f"CreateMutexW failed for {self.name}")
            if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:      # another reader holds this slot
                _k32.CloseHandle(claim)
                continue
            event = _k32.OpenEventW(SYNCHRONIZE, 0, f"{self.name}_WAKE_{slot}")
            if not event:
                _k32.CloseHandle(claim)
                raise FeedError(f"{self.name} has no wake-up signals; restart feeder.py")
            return Wake(slot, claim, event)
        raise FeedError(f"all {WAKE_SLOTS} wake-up slots of {self.name} are in use")

    def read(self, attempts: int = 1000, last_bars: int | None = None) -> Snapshot:
        """Return a consistent snapshot of the quote, the bars and the forming bar (see decode_feed for last_bars)."""
        return decode_feed(self._stable_copy(attempts), last_bars)

    def read_ticks(self, attempts: int = 1000) -> TickSnapshot:
        """Return a consistent copy of the tick table (the last ticks, oldest first)."""
        return decode_ticks(self._stable_copy(attempts))

    def read_all(self, attempts: int = 1000, last_bars: int | None = None) -> tuple[Snapshot, TickSnapshot]:
        """Return the quote, the bars and the tick table from one copy, so they always belong together."""
        blob = self._stable_copy(attempts)
        return decode_feed(blob, last_bars), decode_ticks(blob)

    def close(self) -> None:
        if self._view is not None:
            _k32.UnmapViewOfFile(self._view)
            self._view = None
        if self._handle is not None:
            _k32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> "LiveFeed":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
