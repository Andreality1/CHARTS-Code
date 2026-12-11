r"""The one specification every program points to for the MT5 live feed.

Import it (or run it) from any program that reads the feed:

    import feed_spec
    feed_spec.check_map()                      # the memory map agrees with the code (no feeder needed)
    report = feed_spec.validate()              # the live block agrees with the spec (feeder must run)
    snap = feed_spec.read()                    # a consistent copy, decoded
    text = feed_spec.price(snap.quote.bid, snap.digits)

It defines four things, and nothing else:

  1. WHERE   the shared-memory block name (DEFAULT_NAME) and the map file (MAP_FILE).
  2. WHAT    the layout: every field, its byte offset, type and unit, read from memory_map.csv.
  3. HOW     how to read: copy the block, accept it only when the sequence counter is even and
             unchanged, then check the magic number and the layout version.
  4. SHOW    how to present values: price digits from the block, broker time, status words.

HOW TO POINT A PROGRAM AT THIS FILE

  The file is:  C:\Users\Elity\Desktop\CodeTrade\MT5-LiveTimeChart\python\feed_spec.py
  It loads memory_map.csv from the same folder, so keep the two together.

  A program outside that folder loads it by path, with no copy:

      import importlib.util, sys
      path = r"C:\Users\Elity\Desktop\CodeTrade\MT5-LiveTimeChart\python\feed_spec.py"
      sys.path.insert(0, r"C:\Users\Elity\Desktop\CodeTrade\MT5-LiveTimeChart\python")  # live_feed, memory_map.csv
      spec = importlib.util.spec_from_file_location("feed_spec", path)
      feed_spec = importlib.util.module_from_spec(spec)
      sys.modules["feed_spec"] = feed_spec      # needed: the dataclasses in this file look the module up
      spec.loader.exec_module(feed_spec)

  Then use feed_spec.read(), feed_spec.price(), and so on.

CONFIGURE THE READ
  - name: DEFAULT_NAME is the block for XAUUSDm M1. Pass another name to read() or validate() for another
    symbol or timeframe. The feeder must be writing that same name.
  - map: MAP_FILE is memory_map.csv beside this file. The map gives offsets, types and units.
  - staleness: STALE_AFTER_S (5 s). A block not written for longer shows STALE.
  - layout: LAYOUT_VERSION 2 in live_feed.py. A reader refuses any other version.

HOW TO READ (every program does these in order)
  1. Open the block read-only by name. If it is not there, the feeder is not running.
  2. Copy the whole block. Accept the copy only when the sequence counter (offset 32) is even and unchanged
     after the copy. feed_spec.read() does this for you.
  3. Check the magic number (offset 0 = 0x4D54354C) and the layout version (offset 8 = 2).
  4. Read each value at the offset in memory_map.csv: header slots, the quote at 256, the forming bar at 320,
     the closed bars from 384 (64 bytes each, oldest first), and the ticks from the tick_offset in header slot 18.
  5. Show values with the display rules: price() for prices, broker_time() for times, status_of() for the status.

HOW TO CONFIRM (run before trusting the values)
  - Offline, no feeder:      python feed_spec.py --offline   (the map agrees with the code)
  - Live, feeder running:    python feed_spec.py             (the block matches the spec, row by row)
  - In code:                 feed_spec.validate() returns (check, passed, detail) rows; all passed = use it.
  A FAIL line names the check that failed. Stop and fix it before reading further.

TWO SOURCES, AND THE STARTUP ORDER

  Source 1, the week (fills the chart when a program starts):
      python\data\XAUUSDm_M1_history.csv  + .json      written by history_backfill.py, kept current by it
      load_history() returns (bars oldest first, description). Use these bars as the chart's first load.

  Source 2, the live feed (keeps the chart real time, from the tick data):
      Local\MT5LIVE_XAUUSDm_M1 (shared memory), read with read() and read_ticks().
      The feed holds the newest 500 closed bars, the forming bar, the quote and the last 20 ticks.

  Startup, in this order (every new program):
      1. bars = load_history()[0]                       draw the week
      2. snap = read()                                  the live feed now
      3. chart = joined_bars(bars, snap.closed)         the week, then the live closed bars that follow it
      4. Loop on read_ticks(): a tick with seq greater than the last seq you hold is new. Update the quote and the
         forming bar from each read(). A closed bar that is newer than your last bar is appended to the chart.
  The check that the two sources agree before you trust them: validate_sources() (see its rows).

Command line:

    python feed_spec.py --sources  # check the week file against the live feed (feeder must run)
    python feed_spec.py            # validate the memory map, then the live block if a feeder runs
    python feed_spec.py --offline  # only the memory map (no MT5, no feeder)

Layout version 2. Bump SPEC_VERSION and the map when the layout changes.
"""

from __future__ import annotations

import csv
import struct
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import live_feed as lf

SPEC_VERSION = 1
DEFAULT_NAME = r"Local\MT5LIVE_XAUUSDm_M1"      # the block name is the address on this PC
MAP_FILE = Path(__file__).with_name("memory_map.csv")
STALE_AFTER_S = 5.0                              # no write this long = the feeder stopped or MT5 is closed

STATUS_WORDS = {"live": "live", "stale": "STALE", "stopped": "STOPPED"}

# The header slot names, in slot order (slot k is at byte 8*k). Must match memory_map.csv.
HEADER_SLOTS = [
    "magic", "layout_version", "total_bytes", "header_bytes", "seq", "status", "timeframe", "digits", "point",
    "closed_capacity", "closed_count", "live_offset", "forming_offset", "closed_offset", "bar_bytes", "publishes",
    "published_utc", "last_bar_time", "tick_offset", "tick_capacity", "tick_count", "newest_tick_seq", "tick_bytes",
    "publish_ns",
]
# The fields of each record, in order (each is one float64 unless noted).
QUOTE_FIELDS = list(lf.Quote._fields)
BAR_FIELDS = list(lf.Bar._fields)
TICK_FIELDS = list(lf.Tick._fields)


@dataclass(frozen=True)
class MapEntry:
    kind: str        # header, symbol, quote, forming, closed_bar, tick
    name: str
    offset: str      # a number, or "tick_offset+N" for tick rows (the start is in header slot 18)
    stride: int      # bytes between records of the same kind (0 when there is only one)
    type: str
    unit: str
    meaning: str


def load_map(path: Path = MAP_FILE) -> list[MapEntry]:
    """Read memory_map.csv. Raises FileNotFoundError when it is missing."""
    with path.open(newline="", encoding="utf-8") as f:
        return [
            MapEntry(r["kind"], r["name"], r["offset"], int(r["stride"] or 0), r["type"], r["unit"], r["meaning"])
            for r in csv.DictReader(f)
        ]


def check_map(path: Path = MAP_FILE) -> list[str]:
    """Compare the memory map with the code. Returns the problems found (an empty list = all agree)."""
    problems: list[str] = []
    try:
        entries = load_map(path)
    except FileNotFoundError:
        return [f"memory map not found: {path}"]
    header = {e.name: e for e in entries if e.kind == "header"}
    for index, name in enumerate(HEADER_SLOTS):
        e = header.get(name)
        if e is None:
            problems.append(f"header slot {index} ({name}) missing from the map")
        elif int(e.offset) != index * 8:
            problems.append(f"header {name}: map says {e.offset}, code says {index * 8}")
    sym = [e for e in entries if e.kind == "symbol"]
    if not sym or int(sym[0].offset) != lf.NAME_OFFSET:
        problems.append(f"symbol: map must put it at {lf.NAME_OFFSET}")
    for kind, fields, base, stride in (
        ("quote", QUOTE_FIELDS, lf.LIVE_OFFSET, 0),
        ("forming", BAR_FIELDS, lf.FORMING_OFFSET, 0),
        ("closed_bar", BAR_FIELDS, lf.CLOSED_OFFSET, lf.BAR_BYTES),
        ("tick", TICK_FIELDS, None, lf.TICK_BYTES),
    ):
        rows = [e for e in entries if e.kind == kind]
        if [e.name for e in rows] != fields:
            problems.append(f"{kind}: field names or order differ from the decoder")
            continue
        if base is not None:
            for i, e in enumerate(rows):
                if int(e.offset) != base + 8 * i:
                    problems.append(f"{kind} {e.name}: map offset {e.offset}, code {base + 8 * i}")
                if stride and e.stride != stride:
                    problems.append(f"{kind} {e.name}: stride {e.stride}, code {stride}")
        elif any(e.stride != stride for e in rows):
            problems.append(f"{kind}: stride must be {stride}")
    return problems


HISTORY_FILE = Path(__file__).with_name("data") / "XAUUSDm_M1_history.csv"   # written by history_backfill.py


def load_history(path: Path = HISTORY_FILE) -> tuple[list[dict], dict]:
    """Read the history file: (bars oldest first, meta). Each bar uses the feed's field names.
    Raises FileNotFoundError when history_backfill.py has not been run yet."""
    import json  # noqa: PLC0415

    with path.open(newline="", encoding="utf-8") as f:
        bars = [{k: (float(v) if k in ("open", "high", "low", "close") else int(v)) for k, v in r.items()}
                for r in csv.DictReader(f)]
    meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    return bars, meta


HISTORY_STEP_S = 60          # M1 bars


def joined_bars(history: list[dict], closed) -> list[dict]:
    """The week first, then the live closed bars newer than the week's last bar. Oldest first, no duplicates."""
    last = history[-1]["time"] if history else 0
    live = [{"time": b.time, "open": b.open, "high": b.high, "low": b.low, "close": b.close,
             "tick_volume": b.tick_volume, "real_volume": b.real_volume, "spread": b.spread}
            for b in closed if b.time > last]
    return history + live


def continuity_rows(bars: list[dict], meta: dict) -> list[tuple[str, bool, str]]:
    """Checks on the week file by itself."""
    times = [b["time"] for b in bars]
    return [
        ("week file has bars", bool(bars), f"{len(bars)} bars"),
        ("week file count matches its description", len(bars) == meta.get("count"),
         f"file {len(bars)}, description {meta.get('count')}"),
        ("week file in time order, no duplicates", all(a < b for a, b in zip(times, times[1:])), ""),
        ("week file last bar matches its description", bool(bars) and times[-1] == meta.get("last_bar_time"),
         f"{times[-1] if times else None}"),
    ]


def overlap_rows(bars: list[dict], closed) -> list[tuple[str, bool, str]]:
    """Checks that the week file and the live feed agree where they overlap."""
    if not bars:
        return [("week file present for the live feed", False, "no bars")]
    last = bars[-1]["time"]
    by_time = {b["time"]: b for b in bars}
    if not closed:
        return [("live feed has closed bars", False, "none yet")]
    behind = (closed[-1].time - last) // HISTORY_STEP_S
    overlap = [b for b in closed if b.time in by_time]
    differ = [b.time for b in overlap
              if (by_time[b.time]["open"], by_time[b.time]["high"], by_time[b.time]["low"],
                  by_time[b.time]["close"]) != (b.open, b.high, b.low, b.close)]
    reaches = closed[0].time <= last + HISTORY_STEP_S          # the feed starts at or before the week's end
    return [
        ("live feed starts at or before the week file ends", reaches,
         f"feed starts {closed[0].time}, week ends {last}"),
        ("week file is current with the live feed", behind <= 2,
         f"week ends {behind} bars before the feed's newest closed bar (2 allowed)"),
        ("overlapping bars identical", bool(overlap) and not differ,
         f"{len(overlap)} compared, {len(differ)} differ"),
    ]


def validate_sources(name: str = DEFAULT_NAME, history_path: Path = HISTORY_FILE) -> list[tuple[str, bool, str]]:
    """Check the week file, then the live feed, then that they agree. Returns (check, passed, detail) rows."""
    try:
        bars, meta = load_history(history_path)
    except FileNotFoundError:
        return [("week file found", False, f"not found: {history_path} (run history_backfill.py)")]
    rows = continuity_rows(bars, meta)
    try:
        with lf.LiveFeed(name) as feed:
            snap = feed.read()
            ticks = feed.read_ticks()
    except lf.FeedError as exc:
        return rows + [("live feed readable", False, str(exc))]
    rows.append(("live feed readable", True, name))
    rows += overlap_rows(bars, snap.closed)
    rows.append(("tick table has ticks", bool(ticks.rows), f"newest tick seq {ticks.newest_seq}"))
    return rows


def read(name: str = DEFAULT_NAME) -> lf.Snapshot:
    """The HOW of reading: a consistent copy of the block, decoded. Raises FeedError or FeedNotRunning."""
    with lf.LiveFeed(name) as feed:
        return feed.read()


def read_ticks(name: str = DEFAULT_NAME) -> lf.TickSnapshot:
    with lf.LiveFeed(name) as feed:
        return feed.read_ticks()


def status_of(snap: lf.Snapshot | lf.TickSnapshot, now: float | None = None) -> str:
    """live, STALE or STOPPED, the same words in every program."""
    if not snap.running:
        return STATUS_WORDS["stopped"]
    age = (time.time() if now is None else now) - snap.published_utc
    return STATUS_WORDS["stale" if age > STALE_AFTER_S else "live"]


def price(value: float, digits: int) -> str:
    """A price with the symbol's own digits (3 for XAUUSDm)."""
    return f"{value:.{digits}f}"


def broker_time(seconds: int, msc: int = 0) -> str:
    """MT5 times are the broker's clock. Shown as they are, with no time-zone change."""
    text = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(seconds))
    return f"{text}.{msc % 1000:03d}" if msc else text


def validate(name: str = DEFAULT_NAME) -> list[tuple[str, bool, str]]:
    """Check one live block against the spec. Returns (check, passed, detail) rows."""
    rows: list[tuple[str, bool, str]] = []
    problems = check_map()
    rows.append(("memory map agrees with the code", not problems, "; ".join(problems) or "all fields match"))
    try:
        with lf.LiveFeed(name) as feed:
            blob = feed._stable_copy(1000)
    except lf.FeedError as exc:
        rows.append(("feeder running and block readable", False, str(exc)))
        return rows
    rows.append(("feeder running and block readable", True, name))
    h = struct.unpack_from(f"<{lf.NUM_SLOTS}d", blob, 0)
    rows.append(("magic number", int(h[lf.H_MAGIC]) == lf.MAGIC, hex(int(h[lf.H_MAGIC]))))
    rows.append(("layout version", int(h[lf.H_VERSION]) == lf.LAYOUT_VERSION, str(int(h[lf.H_VERSION]))))
    rows.append(("block size matches header", int(h[lf.H_TOTAL]) == len(blob), f"{len(blob)} bytes"))
    snap = lf.decode_feed(blob)
    tks = lf.decode_ticks(blob)
    rows.append(("symbol and digits", bool(snap.symbol) and snap.digits > 0, f"{snap.symbol} digits {snap.digits}"))
    rows.append(("closed bars within capacity", len(snap.closed) <= snap.capacity,
                 f"{len(snap.closed)} of {snap.capacity}"))
    rows.append(("tick rows within capacity", len(tks.rows) <= tks.capacity, f"{len(tks.rows)} of {tks.capacity}"))
    rows.append(("status", snap.running, status_of(snap)))
    return rows


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    offline = "--offline" in args
    if "--sources" in args:
        rows = validate_sources()
    elif offline:
        rows = [("memory map agrees with the code", not check_map(), "")]
    else:
        rows = validate()
    ok = True
    for label, passed, detail in rows:
        ok = ok and passed
        print(f"{'PASS' if passed else 'FAIL'}  {label}" + (f"  ({detail})" if detail else ""))
    print("ALL PASS" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
