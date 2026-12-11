"""Local website for the GOLD ORB backtests on HistData's one-minute XAU/USD bars.

Start it with start_website.bat in this folder.
Then open  http://127.0.0.1:8765  in a browser. Press Ctrl+C in the window to stop it.

It loads the hourly, 15-minute and 5-minute bars in UTC, saved in HistData-Website\cache and built from the 16 zip files in
HistData-Website\data when those change (see histdata_cache.py), and runs the
rules in gold_orb\\strategy.py with the values set on the page. It does not connect to MetaTrader 5 or any broker,
downloads nothing, and sends no orders.
"""
import bisect
import datetime as dt
import json
import math
import sys
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
GOLD = HERE.parent / "gold_orb"  # the strategy folder in HistData-Program, shared with the Live Lab
WEB = HERE / "web"
DATA = HERE.parent.parent / "data" / "HistData-XAUUSD-M1"  # the chart data, in HistData-Website\data
sys.path.insert(0, str(GOLD))
import strategy as S  # noqa: E402  the GOLD ORB rules, unchanged
import validate as V  # noqa: E402  the statistics used by the validation reports
sys.path.insert(0, str(HERE.parent))  # HistData-Program, where histdata_cache.py is
import histdata_cache  # noqa: E402  the saved bars, built from the zip files when they change

PORT = 8765
POINT = 0.001
SPREAD_POINTS = 200          # 200 points = $0.20 on every bar, the typical spread in the saved Exness data
EST_TO_UTC = 5 * 3600        # HistData timestamps are fixed EST (UTC-5)
FROM_UTC = int(dt.datetime(2021, 11, 15, tzinfo=dt.timezone.utc).timestamp())
TIMEFRAMES = {"H1": 3600, "M15": 900, "M5": 300}
MAX_BARS = 25000             # the most bars one page request returns

STATE = {}                   # filled at start-up, one entry per timeframe


def load_all():
    """Loads the bars of every timeframe: from the saved bars (histdata_cache.py) when the zip files have not changed,
    otherwise from the zip files, which are then saved again. Returns where the bars came from."""
    bars, source = histdata_cache.load(DATA)
    for name in TIMEFRAMES:
        columns = bars[name]
        done = len(columns["time"]) - 1                             # the newest bar may be incomplete, as in validate.py
        times = [int(t) * 1000 for t in columns["time"][:done]]     # milliseconds, as in validate.py
        opens = list(columns["open"][:done])
        highs = list(columns["high"][:done])
        lows = list(columns["low"][:done])
        closes = list(columns["close"][:done])
        payload = {"point": POINT, "h1": {"time": times, "open": opens, "high": highs, "low": lows,
                                          "close": closes, "spread": [SPREAD_POINTS] * done}}
        STATE[name] = {"times": times, "open": opens, "high": highs, "low": lows, "close": closes,
                       "payload": payload}
    return source


def info():
    return {
        "name": S.NAME,
        "rules": S.RULES,
        "defaults": S.PARAMS,
        "param_info": S.PARAM_INFO,
        "symbol": "XAUUSD (HistData, bid prices)",
        "clock": "UTC",
        "spread_points": SPREAD_POINTS,
        "max_bars": MAX_BARS,
        "timeframes": {n: {"first_ms": st["times"][0], "last_ms": st["times"][-1], "bars": len(st["times"])}
                       for n, st in STATE.items()},
    }


def clean(value):
    """JSON has no infinity: a profit factor with no losses is sent as null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def stats_json(s):
    return {k: clean(v) for k, v in s.items()}


def trade_json(tr):
    entry_ms, entry, stop, exit_ms, exit_px, reason, side = tr
    risk = abs(entry - stop) or 1.0
    return {"entry_ms": entry_ms, "entry": entry, "stop": stop, "exit_ms": exit_ms, "exit": exit_px,
            "reason": reason, "side": side, "r": round(side * (exit_px - entry) / risk, 4)}


def run_backtest(body):
    """Runs the strategy on the whole history with the values sent from the page, and returns the part to show."""
    name = str(body.get("tf", "M5"))
    if name not in STATE:
        raise ValueError("Unknown timeframe: " + name)
    st = STATE[name]
    params = {}
    for key, value in (body.get("params") or {}).items():
        if key not in S.PARAMS:
            continue
        default = S.PARAMS[key]
        if isinstance(default, bool):
            params[key] = bool(value)
        elif isinstance(default, int):
            params[key] = int(float(value))
        else:
            params[key] = float(value)
    res = S.run(st["payload"], params, full_lines=True)
    full = V.with_open(res["trades"], st["payload"], res["open_list"])
    oos = [t for t in full if t[0] >= V.SPLIT_MS]

    times = st["times"]
    end_ms = int(body.get("end_ms") or times[-1])
    start_ms = int(body.get("start_ms") or times[0])
    i0 = bisect.bisect_left(times, start_ms)
    i1 = bisect.bisect_right(times, end_ms)
    clipped = i1 - i0 > MAX_BARS
    if clipped:
        i0 = i1 - MAX_BARS
    if i1 > i0:
        t0, t1 = times[i0], times[i1 - 1]
    else:
        t0, t1 = start_ms, end_ms
        i0 = i1 = 0

    line_ms = res["lines"][0]["ms"]
    j0 = bisect.bisect_left(line_ms, t0)
    j1 = bisect.bisect_right(line_ms, t1)
    return {
        "tf": name,
        "status": res["status"],
        "window": {"start_ms": t0, "end_ms": t1, "bars": i1 - i0, "clipped": clipped},
        "bars": {"time": times[i0:i1], "open": st["open"][i0:i1], "high": st["high"][i0:i1],
                 "low": st["low"][i0:i1], "close": st["close"][i0:i1]},
        "lines": {"ms": line_ms[j0:j1], "high": res["lines"][0]["values"][j0:j1],
                  "low": res["lines"][1]["values"][j0:j1]},
        "trades": [trade_json(tr) for tr in full if tr[0] <= t1 and tr[3] >= t0][-3000:],
        "stats": {"all": stats_json(V.stats(full)), "oos": stats_json(V.stats(oos))},
        "drop_r": clean(V.drawdown_r(full)),
        "params": {**S.PARAMS, **params},
    }


def checks_text():
    path = HERE.parent / "checks" / "results" / "checks.txt"
    return path.read_text(encoding="utf-8") if path.exists() else "No checks saved yet. Run checks\\run_checks.py first."


def report_text(name):
    if name not in TIMEFRAMES:
        raise ValueError("Unknown timeframe: " + name)
    path = GOLD / f"validation-results-HISTDATA-{name}.txt"
    return path.read_text(encoding="utf-8") if path.exists() else f"No saved report for {name} yet."


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass                                 # keep the console quiet

    def send_bytes(self, code, data, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj, code=200):
        self.send_bytes(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        url = urlparse(self.path)
        try:
            if url.path in ("/", "/index.html"):
                return self.send_bytes(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/info":
                return self.send_json(info())
            if url.path == "/api/checks":
                return self.send_bytes(200, checks_text().encode("utf-8"), "text/plain; charset=utf-8")
            if url.path == "/api/report":
                name = parse_qs(url.query).get("tf", ["M5"])[0]
                return self.send_bytes(200, report_text(name).encode("utf-8"), "text/plain; charset=utf-8")
            return self.send_bytes(404, b"Not found", "text/plain; charset=utf-8")
        except ValueError as error:
            return self.send_json({"error": str(error)}, 400)
        except Exception as error:
            return self.send_json({"error": str(error)}, 500)

    def do_POST(self):
        if urlparse(self.path).path != "/api/run":
            return self.send_bytes(404, b"Not found", "text/plain; charset=utf-8")
        try:
            size = int(self.headers.get("Content-Length", "0") or 0)
            body = json.loads(self.rfile.read(size) or b"{}")
            return self.send_json(run_backtest(body))
        except ValueError as error:
            return self.send_json({"error": str(error)}, 400)
        except Exception as error:
            return self.send_json({"error": str(error)}, 500)


if __name__ == "__main__":
    print("Loading the HistData bars...", flush=True)
    print(f"  bars from the {load_all()}", flush=True)
    for name, st in STATE.items():
        print(f"  {name}: {len(st['times'])} bars", flush=True)
    print(f"Open http://127.0.0.1:{PORT} in your browser. Press Ctrl+C here to stop.", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
