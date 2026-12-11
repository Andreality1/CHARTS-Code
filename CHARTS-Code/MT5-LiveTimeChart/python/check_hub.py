r"""Check the live feed against MT5 (read only): does the shared memory hold what the terminal reports?

    python check_hub.py                                      # Local\MT5LIVE_XAUUSDm_M1, XAUUSDm, M1
    python check_hub.py --name "Local\MT5LIVE_XAUUSDm_M5" --tf M5

Every check is taken at one moment: the feed must hold the same newest tick as MT5 before the MT5 data is
read, and it must not change while MT5 is read. If it does not, the check is taken again. The MT5 side only
reads data (no orders). Exit code 0 when every check passes.
"""

from __future__ import annotations

import argparse
import time
from typing import NamedTuple

import MetaTrader5 as mt5

from live_feed import FeedError, LiveFeed
from read_live import server_clock

TRIES = 60             # attempts to take one consistent look at the feed and MT5
PAUSE_S = 0.05
TICK_LEAD_S = 2        # MT5 ticks are read from this many seconds before the oldest tick the feed holds


class Check(NamedTuple):
    name: str
    ok: bool
    detail: str


def bar_values(b) -> tuple:
    """One MT5 bar, in the same order as the feed's Bar fields."""
    return (int(b["time"]), float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"]),
            int(b["tick_volume"]), int(b["real_volume"]), int(b["spread"]))


def bar_text(b: tuple, digits: int) -> str:
    return (f"{server_clock(b[0])[11:16]} O {b[1]:.{digits}f} H {b[2]:.{digits}f} "
            f"L {b[3]:.{digits}f} C {b[4]:.{digits}f} V {b[5]}")


def capture(feed: LiveFeed, symbol: str, tf: int):
    """Read the feed and MT5 at one moment. Returns None when they were not at the same moment."""
    snap, ticks = feed.read_all()
    tick = mt5.symbol_info_tick(symbol)
    if tick is None or (tick.bid, tick.ask, tick.time_msc) != (snap.quote.bid, snap.quote.ask, snap.quote.time_msc):
        return None                        # the feed has not caught up with MT5 yet, or MT5 moved on
    forming = mt5.copy_rates_from_pos(symbol, tf, 0, 1)
    if forming is None or len(forming) != 1 or int(forming[0]["time"]) != snap.forming.time:
        return None                        # MT5 opened a new bar that the feed has not published yet
    closed = mt5.copy_rates_from_pos(symbol, tf, 1, len(snap.closed)) if snap.closed else []
    start = (ticks.rows[0].time_msc if ticks.rows else tick.time_msc) - TICK_LEAD_S * 1000
    window = mt5.copy_ticks_from(symbol, start // 1000, 50000, mt5.COPY_TICKS_ALL)
    if closed is None or window is None:
        return None
    again, again_ticks = feed.read_all()
    if (again.quote.time_msc, again.forming.time, again_ticks.newest_seq) != (
            snap.quote.time_msc, snap.forming.time, ticks.newest_seq):
        return None                        # the feed was written while MT5 was being read
    return snap, ticks, tick, forming[0], closed, window


def compare(snap, ticks, tick, forming, closed, window, symbol: str, tf: int) -> list[Check]:
    d = snap.digits
    q = snap.quote
    info = mt5.symbol_info(symbol)
    mine_forming = tuple(snap.forming)
    theirs_forming = bar_values(forming)
    checks = [
        Check("feed header", snap.symbol == symbol and snap.timeframe == tf and snap.running
              and snap.digits == info.digits,
              f"feed {snap.symbol} tf {snap.timeframe} digits {snap.digits} running {snap.running} | "
              f"MT5 {symbol} tf {tf} digits {info.digits}"),
        Check("live quote", (q.bid, q.ask, q.last, q.volume, q.time_msc, q.flags, q.volume_real) ==
              (tick.bid, tick.ask, tick.last, int(tick.volume), tick.time_msc, int(tick.flags),
               float(tick.volume_real)),
              f"feed bid {q.bid:.{d}f} ask {q.ask:.{d}f} | MT5 bid {tick.bid:.{d}f} ask {tick.ask:.{d}f} "
              f"at {server_clock(tick.time_msc // 1000, tick.time_msc)[11:]}"),
        Check("spread", q.spread_points == int(forming["spread"]),
              f"feed {q.spread_points} pts | MT5 {int(forming['spread'])} pts"),
        Check("forming bar", mine_forming == theirs_forming,
              f"feed {bar_text(mine_forming, d)} | MT5 {bar_text(theirs_forming, d)}"),
    ]

    mine_closed = [tuple(b) for b in snap.closed]
    theirs_closed = sorted((bar_values(r) for r in closed), key=lambda b: b[0])
    k = min(len(mine_closed), len(theirs_closed))
    diff = sum(1 for a, b in zip(mine_closed[len(mine_closed) - k:], theirs_closed[len(theirs_closed) - k:])
               if a != b)
    newest = f"newest feed {bar_text(mine_closed[-1], d)}" if mine_closed else "the feed has no closed bars"
    checks.append(Check("closed bars", diff == 0,
                        f"{k} newest compared, {diff} differ (feed holds {len(mine_closed)}, "
                        f"MT5 returned {len(theirs_closed)}); {newest}"))

    mine_ticks = [(t.time_msc, t.bid, t.ask, t.last, t.volume, t.flags) for t in ticks.rows]
    theirs_ticks = [(int(r["time_msc"]), float(r["bid"]), float(r["ask"]), float(r["last"]),
                     int(r["volume"]), int(r["flags"]))
                    for r in window if int(r["time_msc"]) <= tick.time_msc]
    n = len(mine_ticks)
    same = n == 0 or theirs_ticks[-n:] == mine_ticks
    if ticks.rows:
        last = ticks.rows[-1]
        newest = f"newest feed #{last.seq} at {server_clock(last.time_msc // 1000, last.time_msc)[11:]}"
    else:
        newest = "the feed has no ticks yet"
    checks.append(Check(f"last {n} ticks", same,
                        f"{n} ticks compared: {'identical and in order' if same else 'DIFFER'}; {newest}"))
    return checks


def report(checks: list[Check], name: str, symbol: str, attempt: int) -> bool:
    print(f"feed {name}  vs  MT5 {symbol}   (taken on attempt {attempt})")
    for c in checks:
        print(f"  {'PASS' if c.ok else 'FAIL'}  {c.name:<14} {c.detail}")
    ok = all(c.ok for c in checks)
    print("result: all checks passed" if ok else "result: FAILED")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the live feed against MT5 (read only).")
    parser.add_argument("--name", default=r"Local\MT5LIVE_XAUUSDm_M1",
                        help="shared-memory name (default: %(default)s)")
    parser.add_argument("--symbol", default="XAUUSDm", help="symbol as the broker names it (default: %(default)s)")
    parser.add_argument("--tf", default="M1", help="timeframe the feeder runs (default: %(default)s)")
    args = parser.parse_args()
    tf = getattr(mt5, f"TIMEFRAME_{args.tf.upper()}", None)
    if tf is None:
        print(f"FAIL  unknown timeframe {args.tf}")
        return 2
    try:
        feed = LiveFeed(args.name)
    except FeedError as exc:
        print(f"FAIL  {exc}")
        return 1
    try:
        if not mt5.initialize():
            print(f"FAIL  cannot reach the MT5 terminal: {mt5.last_error()}")
            return 2
        try:
            if mt5.symbol_info(args.symbol) is None:
                print(f"FAIL  {args.symbol} is not known to the terminal")
                return 2
            mt5.symbol_select(args.symbol, True)
            got, attempt = None, 0
            for attempt in range(1, TRIES + 1):
                try:
                    got = capture(feed, args.symbol, tf)
                except FeedError as exc:
                    print(f"FAIL  {exc}")
                    return 1
                if got is not None:
                    break
                time.sleep(PAUSE_S)
            if got is None:
                print(f"FAIL  the feed and MT5 were not at the same moment in {TRIES} tries "
                      "(is feeder.py running for this symbol and timeframe?)")
                return 1
            ok = report(compare(*got, symbol=args.symbol, tf=tf), args.name, args.symbol, attempt)
            return 0 if ok else 1
        finally:
            mt5.shutdown()
    finally:
        feed.close()


if __name__ == "__main__":
    raise SystemExit(main())
