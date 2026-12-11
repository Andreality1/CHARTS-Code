r"""Print the live MT5 feed from shared memory. Start feeder.py for the symbol first.

    python read_live.py                                  # Local\MT5LIVE_XAUUSDm_M1, one line per change
    python read_live.py --name "Local\MT5LIVE_XAUUSDm_H1"
    python read_live.py --once --bars 10                 # one full snapshot, then exit
    python read_live.py --spin                           # no waiting: check the header in a tight loop
"""

from __future__ import annotations

import argparse
import sys
import time

from live_feed import FeedError, LiveFeed, Snapshot

TF_NAMES = {
    1: "M1", 2: "M2", 3: "M3", 4: "M4", 5: "M5", 6: "M6", 10: "M10", 12: "M12", 15: "M15",
    20: "M20", 30: "M30", 16385: "H1", 16386: "H2", 16387: "H3", 16388: "H4", 16390: "H6",
    16392: "H8", 16396: "H12", 16408: "D1", 32769: "W1", 49153: "MN1",
}
STALE_AFTER_S = 5.0      # no write for this long = the feeder has stopped or MT5 is not running
REPRINT_AFTER_S = 30.0   # print a line at least this often, even when nothing changed


def server_clock(seconds: int, msc: int = 0) -> str:
    """MT5 times are the broker's clock, so they are shown as-is, without a time-zone conversion."""
    text = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(seconds))
    return f"{text}.{msc % 1000:03d}" if msc else text


def status_word(snap: Snapshot) -> str:
    if not snap.running:
        return "STOPPED"
    return "STALE" if time.time() - snap.published_utc > STALE_AFTER_S else "live"


def one_line(snap: Snapshot) -> str:
    d = snap.digits
    q, f = snap.quote, snap.forming
    newest = (f"{server_clock(snap.closed[-1].time)} C {snap.closed[-1].close:.{d}f}"
              if snap.closed else "none yet")
    return (
        f"{time.strftime('%H:%M:%S')} {status_word(snap):<7} "
        f"bid {q.bid:.{d}f} ask {q.ask:.{d}f} | "
        f"bar {server_clock(f.time)[11:16]} O {f.open:.{d}f} H {f.high:.{d}f} "
        f"L {f.low:.{d}f} C {f.close:.{d}f} ticks {f.tick_volume} | "
        f"newest closed {newest} ({len(snap.closed)} stored)"
    )


def full_view(snap: Snapshot, nbars: int) -> str:
    d = snap.digits
    q, f = snap.quote, snap.forming
    age = time.time() - snap.published_utc
    lines = [
        f"{snap.symbol}  timeframe={TF_NAMES.get(snap.timeframe, snap.timeframe)}  digits={d}  point={snap.point}",
        f"status: {status_word(snap)}  publishes={snap.publishes}  last write {age:.1f} s ago  capacity={snap.capacity}",
        f"quote : bid {q.bid:.{d}f}  ask {q.ask:.{d}f}  last {q.last:.{d}f}  volume {q.volume}  "
        f"spread {q.spread_points} pt  tick {server_clock(q.time_msc // 1000, q.time_msc)}",
        f"forming: {server_clock(f.time)}  O {f.open:.{d}f}  H {f.high:.{d}f}  L {f.low:.{d}f}  "
        f"C {f.close:.{d}f}  ticks {f.tick_volume}",
        f"closed bars: {len(snap.closed)} stored, showing the newest {min(nbars, len(snap.closed))}",
    ]
    for b in (snap.closed[-nbars:] if nbars > 0 else []):
        lines.append(
            f"  {server_clock(b.time)}  O {b.open:.{d}f}  H {b.high:.{d}f}  L {b.low:.{d}f}  "
            f"C {b.close:.{d}f}  ticks {b.tick_volume}  spread {b.spread}"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Read the live MT5 feed from shared memory.")
    parser.add_argument("--name", default=r"Local\MT5LIVE_XAUUSDm_M1",
                        help="shared-memory name (default: %(default)s)")
    parser.add_argument("--bars", type=int, default=5, help="closed bars to show with --once (default: 5)")
    parser.add_argument("--once", action="store_true", help="print one full snapshot and exit")
    parser.add_argument("--spin", action="store_true",
                        help="do not wait for the feeder's signal; check the header in a tight loop")
    args = parser.parse_args()

    try:
        feed = LiveFeed(args.name)
    except FeedError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    with feed:
        if args.once:
            print(full_view(feed.read(), args.bars))
            return 0
        wake = None if args.spin else feed.open_wake()
        print(f"reading {args.name}  (Ctrl+C to stop)", flush=True)
        last_key = None
        last_print = 0.0
        try:
            while True:
                if wake is not None:
                    wake.wait(500)            # sleeps until the feeder publishes (or 0.5 s passes)
                try:
                    snap = feed.read()
                except FeedError as exc:
                    print(f"warning: {exc}", file=sys.stderr, flush=True)
                    time.sleep(0.2)
                    continue
                key = (snap.quote, snap.forming, snap.closed[-1] if snap.closed else None, status_word(snap))
                now = time.time()
                if key != last_key or now - last_print >= REPRINT_AFTER_S:
                    print(one_line(snap), flush=True)
                    last_key, last_print = key, now
        except KeyboardInterrupt:
            pass
        finally:
            if wake is not None:
                wake.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
