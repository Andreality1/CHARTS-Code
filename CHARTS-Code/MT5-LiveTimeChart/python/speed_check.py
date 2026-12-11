r"""Speed check: how fast a program gets each write of the live feed.

    python speed_check.py                 # 30 seconds, waits for the feeder's signal (how programs read)
    python speed_check.py --seconds 60
    python speed_check.py --last-bars 20  # decode only the newest 20 closed bars
    python speed_check.py --spin          # never waits: the fastest read, but it uses a whole core

For every write it measures the time from the feeder's write (the publish time stored in the block) to the
moment this program holds a consistent copy and has decoded it. These are the same steps as
LiveFeed.read_all(). It prints one JSON line: the number of writes, the delay (median, 90th and 99th
percentile, worst) in milliseconds, the decode time alone, and how many writes were merged because this
program was still busy with the previous one.

Run it alone, or run several copies at once to see what several programs get. Run it with the chart open in
the browser to see what the display channel costs. The numbers are only meaningful on this PC.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time

from live_feed import FeedError, FeedNotRunning, LiveFeed, decode_feed, decode_ticks

DEFAULT_NAME = r"Local\MT5LIVE_XAUUSDm_M1"


def summarize(values: list[float]) -> dict:
    """Median, 90th and 99th percentile and the largest value, rounded to 4 decimals."""
    if not values:
        return {"median": None, "p90": None, "p99": None, "max": None}
    ordered = sorted(values)

    def pick(fraction: float) -> float:
        return ordered[min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))]

    return {
        "median": round(statistics.median(ordered), 4),
        "p90": round(pick(0.90), 4),
        "p99": round(pick(0.99), 4),
        "max": round(ordered[-1], 4),
    }


def measure(name: str, seconds: float, spin: bool, last_bars: int | None = None) -> dict:
    feed = LiveFeed(name)                        # raises FeedNotRunning when no feeder is running
    wake = None if spin else feed.open_wake()
    delays: list[float] = []
    decodes: list[float] = []
    seen = None                                  # the publish count of the last write this program handled
    merged = 0                                   # writes that arrived while this program was still busy
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            if wake is not None and not wake.wait(500):
                continue
            try:
                blob = feed._stable_copy(1000)   # the copy step of LiveFeed.read_all()
            except FeedError:
                continue
            start = time.perf_counter_ns()
            snap = decode_feed(blob, last_bars)
            ticks = decode_ticks(blob)
            done = time.perf_counter_ns()
            if seen is None:                     # the first copy is the starting point, not a measurement
                seen = snap.publishes
                continue
            if snap.publishes == seen or ticks.publish_ns == 0:
                continue
            if snap.publishes > seen + 1:
                merged += snap.publishes - seen - 1
            seen = snap.publishes
            delays.append((done - ticks.publish_ns) / 1e6)
            decodes.append((done - start) / 1e6)
    finally:
        if wake is not None:
            wake.close()
        feed.close()
    return {
        "mode": "spin" if spin else "wait",
        "bars": "all" if last_bars is None else last_bars,
        "seconds": seconds,
        "writes": len(delays),
        "merged": merged,
        "delay_ms": summarize(delays),
        "decode_ms": summarize(decodes),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure how fast a program gets each write of the live feed.")
    parser.add_argument("--name", default=DEFAULT_NAME, help="shared-memory name (default: %(default)s)")
    parser.add_argument("--seconds", type=float, default=30.0, help="how long to measure (default: %(default)s)")
    parser.add_argument("--last-bars", type=int, default=None,
                        help="decode only the newest this many closed bars (default: all of them)")
    parser.add_argument("--spin", action="store_true",
                        help="never wait for the signal: the fastest read, but it uses a whole core")
    args = parser.parse_args(argv)
    try:
        result = measure(args.name, args.seconds, args.spin, args.last_bars)
    except FeedNotRunning:
        print(json.dumps({"error": f"no feeder is running for {args.name}"}), flush=True)
        return 1
    except FeedError as exc:
        print(json.dumps({"error": str(exc)}), flush=True)
        return 1
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
