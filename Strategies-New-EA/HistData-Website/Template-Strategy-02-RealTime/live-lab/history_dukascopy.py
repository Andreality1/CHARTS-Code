r"""History from Dukascopy's public feed (no account needed), kept as closed one-minute bars.

    python history_dukascopy.py                       # the last 14 days up to now (UTC) -> data\XAUUSDm_M1_dukascopy.csv
    python history_dukascopy.py --days 14 --dry-run   # list the files it would fetch; nothing is downloaded

Source: https://datafeed.dukascopy.com/datafeed/XAUUSD/YYYY/MM/DD/BID_candles_min_1.bi5, one file per UTC day.
Months count from 0 (November is 10). Each file is LZMA-compressed and holds 1440 records of 24 bytes, big-endian:
seconds from the start of the day, then open, close, low and high as int32 (divide by 1000 for XAUUSD), then the
volume as float32. Minutes with zero volume are the closed minutes of the market; they are dropped, as in the MT5
history. The bars are bid prices in UTC. The source has no tick counts or spreads, so tick_volume, real_volume and
spread are written as 0; the .json file beside the .csv says so.

A day with no daily file yet (30 Nov while it is open) is built from its hourly tick files instead, one per UTC hour,
at ..../HHh_ticks.bi5. Each record is 20 bytes, big-endian: milliseconds from the start of the hour, ask, bid (int32,
divide by 1000 for XAUUSD), then two volumes. The bid of each tick is folded into one-minute bars: the first tick is
the open, the last is the close, and the highest and lowest bids are the high and low.

Each downloaded file is kept in its own folder under data\raw_dukascopy, so nothing is downloaded twice. Pauses
between requests are PAUSE_S seconds. If the server answers 503 (Server Unavailable) or 429 (too many requests), the pause becomes BUSY_PAUSE_S
and the script waits BUSY_WAIT_S seconds before trying again, up to MAX_BUSY_RETRIES times.
Downloads use curl.exe, which checks certificates against the Windows certificate store. Python's own certificate
list could not verify this server on this PC.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import lzma
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
DATA_DIR = PROJECT / "data"
RAW_DIR = DATA_DIR / "raw_dukascopy"
OUT_BASE = DATA_DIR / "XAUUSDm_M1_dukascopy"
BASE_URL = "https://datafeed.dukascopy.com/datafeed/XAUUSD"
CANDLE_FILE = "BID_candles_min_1.bi5"
PRICE_SCALE = 1000          # XAUUSD prices are stored as integers in thousandths of a dollar
PAUSE_S = 15.0              # wait between requests
BUSY_PAUSE_S = 45.0         # the pause after the server has answered 503
BUSY_WAIT_S = 600.0         # how long to wait after a 503 before trying again
MAX_BUSY_RETRIES = 6        # 503 answers tolerated before the script stops
COLUMNS = ["time", "open", "high", "low", "close", "tick_volume", "real_volume", "spread"]


class ServerBusy(RuntimeError):
    """Dukascopy answered 503. The caller waits and tries again."""


def day_url(day: dt.date) -> str:
    return f"{BASE_URL}/{day.year}/{day.month - 1:02d}/{day.day:02d}/{CANDLE_FILE}"


def hour_url(day: dt.date, hour: int) -> str:
    return f"{BASE_URL}/{day.year}/{day.month - 1:02d}/{day.day:02d}/{hour:02d}h_ticks.bi5"


def fetch(url: str, folder: Path, name: str) -> tuple[Path | None, bool]:
    """Download one file into its folder. Returns (path, requested): path is None when the server has no file (404),
    and requested is False when the file was already there and nothing was asked of the server."""
    target = folder / name
    if target.exists():
        return target, False
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / (name + ".part")
    result = subprocess.run(
        ["curl.exe", "--silent", "--show-error", "--max-time", "90", "-A", "Mozilla/5.0",
         "-o", str(part), "-w", "%{http_code}", url],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:                      # no connection or a timeout: wait and try again, as for a 503
        raise ServerBusy(f"could not reach Dukascopy ({result.stderr.strip()}) for {url}")
    code = result.stdout.strip()
    if code == "200":
        os.replace(part, target)
        return target, True
    if part.exists():
        part.unlink()
    if code == "404":
        return None, True
    if code in ("429", "503"):          # too many requests, or the server is busy: wait, slow down, try again
        raise ServerBusy(f"Dukascopy answered {code} for {url}")
    raise RuntimeError(f"Dukascopy answered {code} for {url}")


def call_with_retries(action, state: dict):
    """Run one request. On 503, wait, slow down, and try again, up to MAX_BUSY_RETRIES times."""
    while True:
        try:
            result = action()
            state["busy"] = 0
            return result
        except ServerBusy as error:
            state["busy"] += 1
            if state["busy"] > MAX_BUSY_RETRIES:
                raise
            print(f"{error}. Waiting {BUSY_WAIT_S / 60:.0f} minutes, then continuing at {BUSY_PAUSE_S:.0f} s "
                  "between requests.", flush=True)
            state["pace"] = BUSY_PAUSE_S
            time.sleep(BUSY_WAIT_S)


def decode_day(path: Path, day_start: int) -> list[tuple]:
    """The closed minutes of one daily candle file, as (time, open, high, low, close) with time in UTC seconds."""
    raw = lzma.decompress(path.read_bytes(), format=lzma.FORMAT_AUTO)
    rows = []
    for offset in range(0, len(raw) - len(raw) % 24, 24):
        second, open_, close, low, high, volume = struct.unpack_from(">Iiiiif", raw, offset)
        if volume <= 0:
            continue
        rows.append((day_start + second, round(open_ / PRICE_SCALE, 3), round(high / PRICE_SCALE, 3),
                     round(low / PRICE_SCALE, 3), round(close / PRICE_SCALE, 3)))
    return rows


def decode_hour_ticks(path: Path, hour_start: int) -> list[tuple]:
    """The bid ticks of one hourly tick file folded into one-minute bars: (time, open, high, low, close)."""
    raw = lzma.decompress(path.read_bytes(), format=lzma.FORMAT_AUTO)
    minutes: dict[int, list[float]] = {}
    for offset in range(0, len(raw) - len(raw) % 20, 20):
        ms, _ask, bid_raw, _ask_volume, _bid_volume = struct.unpack_from(">IIIff", raw, offset)
        bid = bid_raw / PRICE_SCALE
        minute = hour_start + (ms // 60000) * 60
        row = minutes.get(minute)
        if row is None:
            minutes[minute] = [bid, bid, bid, bid]
        else:
            row[1] = max(row[1], bid)
            row[2] = min(row[2], bid)
            row[3] = bid
    return [(t, round(v[0], 3), round(v[1], 3), round(v[2], 3), round(v[3], 3)) for t, v in sorted(minutes.items())]


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the last N days of XAUUSD one-minute bars from Dukascopy.")
    parser.add_argument("--days", type=int, default=14, help="how many days back, up to now (default: %(default)s)")
    parser.add_argument("--dry-run", action="store_true", help="list the files; download nothing")
    args = parser.parse_args(argv)

    end = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    start = end - dt.timedelta(days=args.days)
    days = [start.date() + dt.timedelta(days=i) for i in range((end.date() - start.date()).days + 1)]
    if args.dry_run:
        for day in days:
            print(day, day_url(day))
            if day == end.date():
                for hour in range(end.hour):
                    print("   ", day, f"{hour:02d}h", hour_url(day, hour))
        return 0

    start_ts, end_ts = int(start.timestamp()), int(end.timestamp())
    state = {"pace": PAUSE_S, "busy": 0}
    bars: dict[int, tuple] = {}
    sources: dict[dt.date, str] = {}
    try:
        for day in days:
            day_start = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp())
            folder = RAW_DIR / day.isoformat()
            path = None
            if day != end.date():  # today's daily file appears only after the day ends, so only its hours are asked for
                path, requested = call_with_retries(lambda: fetch(day_url(day), folder, CANDLE_FILE), state)
                if requested:
                    time.sleep(state["pace"])
            if path is not None:
                rows = decode_day(path, day_start)
                sources[day] = "candles"
            else:
                # No daily file yet: use the hourly tick files of the hours that are complete.
                hours = range(end.hour) if day == end.date() else range(24)
                rows = []
                for hour in hours:
                    hour_folder = RAW_DIR / f"{day.isoformat()}-hours" / f"{hour:02d}"
                    name = f"{hour:02d}h_ticks.bi5"
                    hour_path, requested = call_with_retries(
                        lambda: fetch(hour_url(day, hour), hour_folder, name), state)
                    if requested:
                        time.sleep(state["pace"])
                    if hour_path is not None:
                        rows.extend(decode_hour_ticks(hour_path, day_start + hour * 3600))
                    else:
                        print(f"  {day} {hour:02d}h: no tick file on the server yet", flush=True)
                sources[day] = "ticks" if rows else "none"
            kept = 0
            for row in rows:
                if start_ts <= row[0] < end_ts:
                    bars[row[0]] = row
                    kept += 1
            print(f"{day}: {sources[day]}, {kept} bars in the window", flush=True)
    except ServerBusy as error:
        print(f"stopped: {error}. Days already saved are kept; run the script again later.", flush=True)
        return 2

    if not bars:
        print("no bars to write")
        return 1
    data = [bars[t] for t in sorted(bars)]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lines = ",".join(COLUMNS) + "\n"
    lines += "".join(f"{t},{o:.3f},{h:.3f},{lo:.3f},{c:.3f},0,0,0\n" for t, o, h, lo, c in data)
    write_atomic(OUT_BASE.with_suffix(".csv"), lines)
    meta = {
        "symbol": "XAUUSDm",
        "source_symbol": "XAUUSD",
        "timeframe": "M1",
        "source": "Dukascopy public datafeed: daily BID_candles_min_1 files; hourly tick files where no daily file exists",
        "sources_by_day": {day.isoformat(): sources.get(day, "none") for day in days},
        "days_requested": args.days,
        "digits": 3,
        "columns": COLUMNS,
        "count": len(data),
        "first_bar_time": data[0][0],
        "last_bar_time": data[-1][0],
        "window_start_utc": start_ts,
        "window_end_utc": end_ts,
        "written_utc": int(time.time()),
        "note": ("UTC seconds, bid prices, closed one-minute bars; minutes with zero volume are dropped. "
                 "tick_volume, real_volume and spread are 0 because this source does not give them."),
    }
    write_atomic(OUT_BASE.with_suffix(".json"), json.dumps(meta, indent=2) + "\n")
    gaps: dict[int, int] = {}
    for a, b in zip(data, data[1:]):
        step = b[0] - a[0]
        if step != 60:
            gaps[step] = gaps.get(step, 0) + 1
    print(f"wrote {len(data)} bars to {OUT_BASE.with_suffix('.csv')}")
    print("gaps between bars (seconds: count):", dict(sorted(gaps.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
