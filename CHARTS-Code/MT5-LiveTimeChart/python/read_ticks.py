r"""Keep a table of the last ticks in step with the live feed. Only real changes are printed.

    python read_ticks.py                                    # Local\MT5LIVE_XAUUSDm_M1, waits for the feeder
    python read_ticks.py --table                            # also print the whole table after each change
    python read_ticks.py --spin                             # no waiting: check the header in a tight loop
"""

from __future__ import annotations

import argparse
import sys
import time

from live_feed import FeedError, LiveFeed, Tick
from tick_table import SyncResult, TickTable

STATUS_EVERY_S = 10.0


def clock(msc: int) -> str:
    """Broker server time (MT5 stores it as the server's own clock), shown without a time-zone change."""
    return time.strftime("%H:%M:%S", time.gmtime(msc // 1000)) + f".{msc % 1000:03d}"


def tick_text(t: Tick, digits: int) -> str:
    return (f"seq {t.seq:>6}  {clock(t.time_msc)}  bid {t.bid:.{digits}f}  "
            f"ask {t.ask:.{digits}f}  last {t.last:.{digits}f}  vol {t.volume}")


def change_line(res: SyncResult, table: TickTable, digits: int) -> str:
    parts = [time.strftime("%H:%M:%S")]
    n = len(res.new_ticks)
    if n:
        parts.append(f"+{n} new tick{'s' if n != 1 else ''}")
    else:
        parts.append("table values changed (no new tick)")
    if table.rows:
        parts.append(f"newest {tick_text(table.rows[-1], digits)}")
    if res.missed:
        parts.append(f"MISSED {res.missed}")
    if res.restarted:
        parts.append("PUBLISHER RESTARTED")
    return "  |  ".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="Keep a table of the last ticks from the live feed.")
    parser.add_argument("--name", default=r"Local\MT5LIVE_XAUUSDm_M1",
                        help="shared-memory name (default: %(default)s)")
    parser.add_argument("--table", action="store_true", help="print the whole table after each change")
    parser.add_argument("--spin", action="store_true",
                        help="do not wait for the feeder's signal; check the header in a tight loop")
    args = parser.parse_args()

    try:
        feed = LiveFeed(args.name)
    except FeedError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    table = TickTable()
    last_status = time.time()
    wake = None if args.spin else feed.open_wake()
    with feed:
        print(f"keeping the last ticks of {args.name} (Ctrl+C to stop)", flush=True)
        try:
            while True:
                if wake is not None:
                    wake.wait(500)            # sleeps until the feeder publishes (or 0.5 s passes)
                try:
                    snap = feed.read_ticks()
                except FeedError as exc:
                    print(f"warning: {exc}", file=sys.stderr, flush=True)
                    time.sleep(0.2)
                    continue
                res = table.apply(snap.rows)
                if res.updated:
                    print(change_line(res, table, snap.digits), flush=True)
                    if args.table:
                        for row in table.rows:
                            print("      " + tick_text(row, snap.digits), flush=True)
                if time.time() - last_status >= STATUS_EVERY_S:
                    state = "running" if snap.running else "STOPPED"
                    print(f"  publisher {state}  checks {table.checks}  updates {table.updates}  "
                          f"unchanged {table.checks - table.updates}", flush=True)
                    last_status = time.time()
        except KeyboardInterrupt:
            pass
        finally:
            if wake is not None:
                wake.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
