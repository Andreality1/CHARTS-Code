r"""Write the last N days of closed bars to a file, so a chart can show history before the live feed starts.

    python history_backfill.py                      # XAUUSDm M1, the last 30 days -> data\XAUUSDm_M1_history.csv
    python history_backfill.py --days 7 --tf M1 --symbol XAUUSDm   # a shorter window, if ever needed

It reads the terminal (read only), keeps only CLOSED bars (the bar still forming is left out), and writes:

    data\XAUUSDm_M1_history.csv    one row per closed bar, oldest first, broker server time
    data\XAUUSDm_M1_history.json   what the file holds: symbol, timeframe, first and last bar, count, when written

Both files are written to a temporary name first and then renamed, so a reader never sees a half-written file.
Run it before (or as) the feeder starts. The live feed keeps only the newest 500 bars in shared memory; the
file is where the older history lives. Each bar keeps the same fields as the feed (see memory_map.csv).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

DATA_DIR = Path(__file__).with_name("data")
COLUMNS = ["time", "open", "high", "low", "close", "tick_volume", "real_volume", "spread"]


def closed_only(rows: list[tuple], forming_time: int | None) -> list[tuple]:
    """Keep the closed bars, oldest first. A bar whose open time is the forming bar's (or later) is dropped."""
    out = [r for r in rows if forming_time is None or int(r[0]) < forming_time]
    return sorted(out, key=lambda r: int(r[0]))


def write_history(rows: list[tuple], base: Path, meta: dict) -> tuple[Path, Path]:
    """Write <base>.csv and <base>.json. Both are written to .tmp names first, then renamed into place."""
    base.parent.mkdir(parents=True, exist_ok=True)
    csv_path, json_path = base.with_suffix(".csv"), base.with_suffix(".json")
    csv_tmp, json_tmp = csv_path.with_suffix(".csv.tmp"), json_path.with_suffix(".json.tmp")
    with csv_tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow([int(r[0]), r[1], r[2], r[3], r[4], int(r[5]), int(r[6]), int(r[7])])
    json_tmp.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    os.replace(csv_tmp, csv_path)
    os.replace(json_tmp, json_path)
    return csv_path, json_path


def meta_for(symbol: str, tf_name: str, days: int, rows: list[tuple], digits: int) -> dict:
    return {
        "symbol": symbol,
        "timeframe": tf_name,
        "days_requested": days,
        "digits": digits,
        "columns": COLUMNS,
        "count": len(rows),
        "first_bar_time": int(rows[0][0]) if rows else None,
        "last_bar_time": int(rows[-1][0]) if rows else None,
        "written_utc": int(time.time()),
        "note": "broker server time in seconds; closed bars only; the forming bar is not included",
    }


def fetch(symbol: str, tf_name: str, days: int) -> tuple[list[tuple], int | None, int]:
    """Ask the terminal for the bars. Returns (rows, forming bar time, digits). Imports MetaTrader5 here."""
    import MetaTrader5 as mt5  # noqa: PLC0415 - only needed when the terminal is used

    if not mt5.initialize():
        raise RuntimeError(f"cannot reach the MT5 terminal: {mt5.last_error()}")
    try:
        info = mt5.symbol_info(symbol)
        if info is None:
            raise RuntimeError(f"{symbol} is not known to the terminal")
        if not info.visible:
            mt5.symbol_select(symbol, True)
        tf = getattr(mt5, f"TIMEFRAME_{tf_name}", None)
        if tf is None:
            raise RuntimeError(f"no timeframe {tf_name}")
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            raise RuntimeError(f"no tick yet for {symbol}")
        end = int(tick.time)
        start = end - days * 86400
        rates = mt5.copy_rates_range(symbol, tf, start, end)
        if rates is None:
            raise RuntimeError(f"no history returned: {mt5.last_error()}")
        forming = mt5.copy_rates_from_pos(symbol, tf, 0, 1)
        forming_time = int(forming[0]["time"]) if forming is not None and len(forming) else None
        rows = [(int(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
                 int(r["tick_volume"]), int(r["real_volume"]), int(r["spread"])) for r in rates]
        return rows, forming_time, info.digits
    finally:
        mt5.shutdown()


STEP_S = {"M1": 60, "M5": 300, "H1": 3600}     # seconds per bar, for gap detection
FEED_RETRY_S = 2.0


def new_bars(closed, last_time: int) -> list[tuple]:
    """The closed bars (feed Bar objects) that are newer than last_time, as file rows, oldest first."""
    return [(b.time, b.open, b.high, b.low, b.close, b.tick_volume, b.real_volume, b.spread)
            for b in closed if b.time > last_time]


def gap_after(last_time: int, first_new: int, step: int) -> int:
    """Bars missing between the file's last bar and the first new one (0 = none)."""
    if last_time == 0:
        return 0
    return max(0, (first_new - last_time) // step - 1)


def append_rows(csv_path: Path, rows: list[tuple]) -> None:
    with csv_path.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        for r in rows:
            w.writerow([int(r[0]), r[1], r[2], r[3], r[4], int(r[5]), int(r[6]), int(r[7])])


def save_meta(json_path: Path, meta: dict) -> None:
    tmp = json_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, json_path)


def follow(base: Path, feed_name: str, tf_name: str, meta: dict) -> None:
    """Keep the file current from the shared-memory feed. Runs until Ctrl+C.

    Waits for the feeder's signal, reads the closed bars, and appends the ones the file does not have yet.
    If the feeder is not running it waits and tries again. Reads only shared memory, never MT5.
    """
    import live_feed as lf  # noqa: PLC0415 - the feed reader, only needed here

    csv_path, json_path = base.with_suffix(".csv"), base.with_suffix(".json")
    step = STEP_S.get(tf_name, 60)
    last_time = int(meta["last_bar_time"] or 0)
    print(json.dumps({"following": feed_name, "from_bar_time": last_time}), flush=True)
    while True:
        try:
            feed = lf.LiveFeed(feed_name)
        except lf.FeedError:
            time.sleep(FEED_RETRY_S)
            continue
        with feed:
            wake = feed.open_wake()
            try:
                while True:
                    wake.wait(500)
                    try:
                        snap = feed.read()
                    except lf.FeedError:
                        break                             # feeder stopped or restarted: reopen the block
                    new = new_bars(snap.closed, last_time)
                    if not new:
                        continue
                    missing = gap_after(last_time, new[0][0], step)
                    append_rows(csv_path, new)
                    last_time = new[-1][0]
                    meta.update(count=int(meta["count"]) + len(new), last_bar_time=last_time,
                                written_utc=int(time.time()))
                    save_meta(json_path, meta)
                    print(json.dumps({"appended": len(new), "last_bar_time": last_time,
                                      "missing_before": missing}), flush=True)
            except KeyboardInterrupt:
                wake.close()
                return
            wake.close()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Write the last N days (default 30) of closed bars to a file, then keep it current.")
    p.add_argument("--symbol", default="XAUUSDm", help="symbol as the broker names it (default: %(default)s)")
    p.add_argument("--tf", default="M1", help="timeframe (default: %(default)s)")
    p.add_argument("--days", type=int, default=30, help="how many days back (default: %(default)s)")
    p.add_argument("--out", default=None, help="output path without extension (default: data\\<symbol>_<tf>_history)")
    p.add_argument("--feed", default=r"Local\MT5LIVE_XAUUSDm_M1", help="shared-memory feed to follow (default: %(default)s)")
    p.add_argument("--once", action="store_true", help="write the week once and exit (do not follow the feed)")
    args = p.parse_args(argv)
    tf_name = args.tf.upper()
    base = Path(args.out) if args.out else DATA_DIR / f"{args.symbol}_{tf_name}_history"
    try:
        raw, forming_time, digits = fetch(args.symbol, tf_name, args.days)
    except RuntimeError as exc:
        print(f'{{"error": "{exc}"}}', flush=True)
        return 1
    rows = closed_only(raw, forming_time)
    if not rows:
        print('{"error": "no closed bars came back"}', flush=True)
        return 1
    meta = meta_for(args.symbol, tf_name, args.days, rows, digits)
    csv_path, json_path = write_history(rows, base, meta)
    print(json.dumps({"written": str(csv_path), "count": len(rows), "last_bar_time": meta["last_bar_time"]}),
          flush=True)
    if args.once:
        return 0
    try:
        follow(base, args.feed, tf_name, meta)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
