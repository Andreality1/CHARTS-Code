"""EMA 9/21 crossover test chart, on the downloaded HistData files only.

The bars come from downloaded_bars.py. Nothing here reads a trading platform, a broker, live ticks or any saved platform file,
and no order is ever sent. The strategy in strategy.py runs on the closed hourly bars, and this page shows its trades
inside the box you choose. The only file the page writes is styles.json (your shape styles), in this folder.

start_chart.bat starts it: it picks a free port between 8789 and 8799 and prints the link to the chart.
"""
import importlib.util
import json
import os
import re
import sys
import threading
import time
from array import array
from bisect import bisect_left, bisect_right
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import downloaded_bars  # noqa: E402  the only source of bars: the downloaded HistData files

PORT = int(os.environ.get("CHART_PORT", "8785"))  # start_chart.bat picks a free port
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
STRATEGY_FILE = HERE / "strategy.py"
VALIDATION_FILE = HERE / "validation-results.txt"
CACHE_SIZE = 12  # test results kept, so going back to a value already run is instant
OPS_SPLIT_MS = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # in-sample before, out-of-sample after

# Shape styles you set on the page: colour, opacity, thickness, fill, shown or hidden.
STYLES_PATH = HERE / "styles.json"
STYLES_LOCK = threading.Lock()
STYLE_NAME = re.compile(r"^[a-z0-9-]{1,40}$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_STYLES = 100


def validation_text():
    """The text of validation-results.txt in this folder, or None if there is no such file yet."""
    if not VALIDATION_FILE.exists():
        return None
    return VALIDATION_FILE.read_text(encoding="utf-8", errors="replace")


def number(value, low, high):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high


def clean_styles(data):
    """Return the styles if every one is valid, otherwise raise ValueError."""
    if not isinstance(data, dict) or len(data) > MAX_STYLES:
        raise ValueError("Bad styles.")
    clean = {}
    for name, style in data.items():
        if not STYLE_NAME.match(str(name)) or not isinstance(style, dict):
            raise ValueError(f"Bad style {name}.")
        if not (
            isinstance(style.get("color"), str) and COLOR.match(style["color"])
            and number(style.get("opacity"), 0, 1)
            and number(style.get("width"), 0.5, 40)
            and number(style.get("fill"), 0, 1)
            and isinstance(style.get("visible"), bool)
        ):
            raise ValueError(f"Bad values for style {name}.")
        clean[name] = {key: style[key] for key in ("color", "opacity", "width", "fill", "visible")}
    return clean


def load_styles():
    try:
        data = json.loads(STYLES_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    styles = {}
    for name, style in (data.items() if isinstance(data, dict) else ()):
        try:
            styles.update(clean_styles({name: style}))
        except ValueError:
            pass
    return styles


def save_styles(changes):
    changes = clean_styles(changes)
    with STYLES_LOCK:
        styles = load_styles()
        styles.update(changes)
        if len(styles) > MAX_STYLES:
            raise ValueError("Too many styles.")
        temporary = STYLES_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(styles, indent=2) + "\n", encoding="utf-8")
        temporary.replace(STYLES_PATH)
    return styles


def load_strategy(path):
    """Loads strategy.py. It must define NAME, RULES, PARAMS, PARAM_INFO and run(data)."""
    if not path.exists():
        raise SystemExit(f"There is no strategy.py in {path.parent}")
    spec = importlib.util.spec_from_file_location("strategy", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("NAME", "RULES", "PARAMS", "PARAM_INFO", "run"):
        if not hasattr(module, name):
            raise SystemExit(f"{path} does not define {name}")
    return module


def with_open(trades, data, open_trade):
    """The closed trades, plus the open trade valued at the newest closed bar's close."""
    if not open_trade:
        return list(trades)
    return list(trades) + [[open_trade["entry_ms"], open_trade["entry"], open_trade["stop"],
                            data["h1"]["time"][-1], data["h1"]["close"][-1], "open at last price",
                            open_trade["side"]]]


def ops_stats(trades):
    pnl = [t[6] * (t[4] - t[1]) for t in trades]  # side x (exit - entry), in price points
    wins = sum(1 for p in pnl if p > 0)
    gross_win = sum(p for p in pnl if p > 0)
    gross_loss = -sum(p for p in pnl if p <= 0)
    return {
        "trades": len(trades),
        "win_rate": round(100 * wins / len(trades), 1) if trades else None,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss else None,
        "net": round(sum(pnl), 2),
    }


def floating_drop_detail(data, trades, open_trade, start_ms=0, end_ms=None):
    """The largest fall of the account from a high point, with the open trade valued at every bar's close.
    Only the bars from start_ms to end_ms count; end_ms None means the newest bar.
    Returns the fall in points, and the high bar (from_ms) and the low bar (to_ms) of that fall."""
    t, c = data["h1"]["time"], data["h1"]["close"]
    spans = [[tr[0], tr[3], tr[1], tr[6], tr[6] * (tr[4] - tr[1])] for tr in trades]
    if open_trade:
        spans.append([open_trade["entry_ms"], None, open_trade["entry"], open_trade["side"], 0.0])
    realized, worst = 0.0, 0.0
    peak, peak_at = None, None  # the highest equity since start_ms, and the bar it was reached
    fall_from, fall_to = None, None
    idx = 0
    for k in range(len(t)):
        if end_ms is not None and t[k] > end_ms:
            break
        while idx < len(spans) and spans[idx][1] is not None and spans[idx][1] <= t[k]:
            realized += spans[idx][4]
            idx += 1
        floating = 0.0
        if idx < len(spans) and spans[idx][0] <= t[k]:
            floating = spans[idx][3] * (c[k] - spans[idx][2])
        equity = realized + floating
        if t[k] < start_ms:
            continue
        if peak is None or equity > peak:
            peak, peak_at = equity, t[k]
        if equity - peak < worst:
            worst, fall_from, fall_to = equity - peak, peak_at, t[k]
    return {"points": worst, "from_ms": fall_from, "to_ms": fall_to}


def floating_drop(data, trades, open_trade, start_ms=0, end_ms=None):
    """The largest fall of the account from a high point, in points (see floating_drop_detail)."""
    return floating_drop_detail(data, trades, open_trade, start_ms, end_ms)["points"]


def candle_bytes(series):
    """The candles as bytes, for the page: every time (seconds, UTC) as a 32-bit integer, then the open, high, low and
    close as 32-bit floats, each block oldest first. That is 20 bytes a candle."""
    body = array("i", (int(t) for t in series["time"])).tobytes()
    for field in ("open", "high", "low", "close"):
        body += array("f", series[field]).tobytes()
    return body


class TestRunner:
    """Runs the strategy on the downloaded bars with the settings the page sends, and answers the box questions."""

    def __init__(self, data, description, strategy, candles):
        self.data = data                 # the bars the strategy reads (the newest hourly bar left out)
        self.description = description   # where the bars come from, shown on the page
        self.strategy = strategy
        self.candles = candles           # the 5-minute, 15-minute and daily candles (see chart_candles)
        self.candle_payloads = {}        # the same candles as bytes, built on the first request
        self.lock = threading.Lock()
        self.cache = {}                  # the answers already computed, by settings
        self.runs = {}                   # the trades of each run, for the box
        self.last_key = None             # the settings of the last run

    def test_payload(self, request):
        """Runs the strategy with the values sent from the page, on the downloaded bars."""
        bars, strategy = self.data, self.strategy
        if not isinstance(request, dict):
            raise ValueError("Bad request.")
        info = {p["key"]: p for p in strategy.PARAM_INFO}
        params = {}
        for key, value in (request.get("params") or {}).items():
            if key not in info:
                raise ValueError(f"Unknown setting {key}.")
            low, high = info[key]["min"], info[key]["max"]
            if not number(value, low, high):
                raise ValueError(f"{info[key]['label']} must be between {low} and {high}.")
            params[key] = int(value) if isinstance(strategy.PARAMS[key], int) else float(value)
        merged = {**strategy.PARAMS, **params}
        cache_key = json.dumps(merged, sort_keys=True)
        with self.lock:
            cached = self.cache.get(cache_key)
            self.last_key = cache_key  # the box uses the run of these settings
        if cached is not None:
            return {**cached, "updated_ms": int(time.time() * 1000)}
        result = strategy.run(bars, params, full_lines=True)
        closed = result["trades"]
        full = with_open(closed, bars, result["open"])
        o = result["open"]
        with self.lock:
            self.runs[cache_key] = {"closed": closed, "open": o}
            self.last_key = cache_key
            while len(self.runs) > CACHE_SIZE:
                self.runs.pop(next(iter(self.runs)))

        def seconds(values):
            return [v // 1000 for v in values]

        def prices(values):
            return [round(v, 3) for v in values]

        h1 = bars["h1"]
        last_ms = h1["time"][-1]
        windows = {}
        for key, label, days in (("d1", "Last 1 day", 1), ("d2", "Last 2 days", 2), ("d3", "Last 3 days", 3),
                                 ("d5", "Last 5 days", 5), ("d7", "Last 7 days", 7), ("d10", "Last 10 days", 10),
                                 ("d15", "Last 15 days", 15), ("d20", "Last 20 days", 20), ("d30", "Last 30 days", 30),
                                 ("all", "All history", None)):
            start = 0 if days is None else last_ms - days * 86400000
            ended = [x for x in closed if x[3] >= start]
            windows[key] = {"label": label, "from_ms": start, "closed": ops_stats(ended),
                            "drop": round(floating_drop(bars, closed, o, start), 1)}
        payload = {
            "symbol": self.description["symbol"],
            "strategy": {"name": strategy.NAME, "rules": strategy.RULES},
            "data": self.description,
            "validation": validation_text(),
            "status": result["status"],
            "params": merged,
            "defaults": strategy.PARAMS,
            "params_info": strategy.PARAM_INFO,
            "split_ms": OPS_SPLIT_MS,
            "windows": windows,
            "default_window": "d7",
            "updated_ms": int(time.time() * 1000),
            "position": {"time": seconds(result["position"]["ms"]), "value": result["position"]["value"]},
            "h1": {"time": seconds(h1["time"]), "open": prices(h1["open"]), "high": prices(h1["high"]),
                   "low": prices(h1["low"]), "close": prices(h1["close"])},
            "lines": [{"name": line["name"], "style": line["style"], "time": seconds(line["ms"]),
                       "values": [round(v, 4) for v in line["values"]]} for line in result["lines"]],
            "trades": [[e, round(p, 3), round(s, 3), x, round(q, 3), r, side] for e, p, s, x, q, r, side in closed],
            "open": None if o is None else {"entry_ms": o["entry_ms"], "entry": round(o["entry"], 3),
                                            "stop": round(o["stop"], 3), "side": o["side"], "be": o["be"]},
            "marks": [{"ms": m["ms"], "price": round(m["price"], 3), "style": m["style"]} for m in result["marks"]],
            "stats": {
                "all_closed": ops_stats(closed),
                "all_with_open": ops_stats(full),
                "in_sample": ops_stats([x for x in closed if x[0] < OPS_SPLIT_MS]),
                "out_of_sample_closed": ops_stats([x for x in closed if x[0] >= OPS_SPLIT_MS]),
                "out_of_sample_with_open": ops_stats([x for x in full if x[0] >= OPS_SPLIT_MS]),
            },
            "drop": round(floating_drop(bars, closed, o), 1),
        }
        with self.lock:
            self.cache[cache_key] = payload
            while len(self.cache) > CACHE_SIZE:
                self.cache.pop(next(iter(self.cache)))
        return payload

    def box_payload(self, request):
        """Every figure of the box, for the last test run. The box runs from from_ms to to_ms (milliseconds).
        A trade is entered in the box when its entry bar is inside it, closed in the box when its exit is inside it,
        and still open when the box ends if it had not exited by the box's last bar."""
        with self.lock:
            run = self.runs.get(self.last_key)
        if run is None:
            raise ValueError("Run the test first.")
        if not isinstance(request, dict):
            raise ValueError("Bad request.")
        try:
            start_ms = int(request["from_ms"])
            end_ms = int(request["to_ms"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("Bad box.")
        bars, open_trade, closed = self.data, run["open"], run["closed"]
        h1 = bars["h1"]
        start_ms = max(start_ms, h1["time"][0])
        end_ms = min(end_ms, h1["time"][-1])
        if end_ms <= start_ms:
            raise ValueError("The box must end after it starts.")
        first = bisect_left(h1["time"], start_ms)     # the bars first..after-1 are inside the box
        after = bisect_right(h1["time"], end_ms)
        if after <= first:
            raise ValueError("No bars inside the box.")
        last_close = h1["close"][after - 1]

        def line(x):  # a trade as the chart and the table show it
            return [x[0], round(x[1], 3), round(x[2], 3), x[3],
                    round(x[4], 3) if x[4] is not None else None, x[5], x[6]]

        inside = [x for x in closed if start_ms <= x[3] <= end_ms]
        entered = [x for x in closed if start_ms <= x[0] <= end_ms]
        still = [x for x in closed if x[0] <= end_ms < x[3]]
        if open_trade and open_trade["entry_ms"] <= end_ms:
            open_line = [open_trade["entry_ms"], open_trade["entry"], open_trade["stop"], None, None, "open",
                         open_trade["side"]]
            still.append(open_line)
            if start_ms <= open_trade["entry_ms"] <= end_ms:
                entered.append(open_line)
        pnl = [x[6] * (x[4] - x[1]) for x in inside]  # side x (exit - entry), in points
        wins = [p for p in pnl if p > 0]
        losses = [p for p in pnl if p <= 0]
        exits = {}
        for x in inside:
            exits[x[5]] = exits.get(x[5], 0) + 1
        net = sum(pnl)
        floating_end = sum(x[6] * (last_close - x[1]) for x in still)  # the trades still open, at the last close
        drawdown = floating_drop_detail(bars, closed, open_trade, start_ms, end_ms)
        opened = h1["open"][first]
        change = (last_close / opened - 1) * 100 if opened else None
        return {
            "from_ms": start_ms, "to_ms": end_ms, "bars": after - first,
            "entered": {"trades": len(entered), "buys": sum(1 for x in entered if x[6] > 0),
                        "sells": sum(1 for x in entered if x[6] < 0)},
            "closed": {**ops_stats(inside), "won": len(wins), "lost": len(losses),
                       "gross_win": round(sum(wins), 2), "gross_loss": round(-sum(losses), 2),
                       "average": round(net / len(pnl), 2) if pnl else None, "exits": exits},
            "drawdown": {"points": round(drawdown["points"], 2), "from_ms": drawdown["from_ms"],
                         "to_ms": drawdown["to_ms"]},
            "equity_end": {"points": round(net + floating_end, 2), "closed_points": round(net, 2),
                           "open_points": round(floating_end, 2)},
            "still_open": [line(x) for x in still],
            "price": {"first_open": round(opened, 3), "last_close": round(last_close, 3),
                      "change_pct": round(change, 2) if change is not None else None,
                      "high": round(max(h1["high"][first:after]), 3), "low": round(min(h1["low"][first:after]), 3)},
            "trades": [line(x) for x in inside][:300],
        }

    def candles_payload(self, name):
        """The candles of one length (M5, M15 or D1) as bytes, for the page. They are built on the first request."""
        with self.lock:
            body = self.candle_payloads.get(name)
        if body is None:
            series = self.candles.get(name)
            if series is None:
                raise ValueError("Unknown candles. Use tf=M5, M15 or D1.")
            body = candle_bytes(series)
            with self.lock:
                self.candle_payloads[name] = body
        return body


class Handler(BaseHTTPRequestHandler):
    runner = None  # set by main()

    def log_message(self, *args):
        pass

    def _send(self, code, body, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, payload):
        self._send(code, json.dumps(payload).encode(), "application/json")

    def _host_ok(self):
        return self.headers.get("Host") in ALLOWED_HOSTS

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        return origin is None or origin.split("://", 1)[-1] in ALLOWED_HOSTS

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"error": "Not allowed."})
        path = urlparse(self.path).path
        if path == "/":
            return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/chart":
            return self._send(200, (HERE / "chart.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/styles":
            return self._json(200, load_styles())
        if path == "/api/bars":  # ?tf=M5, M15 or D1: the candles, as bytes (see candle_bytes)
            name = parse_qs(urlparse(self.path).query).get("tf", [""])[0].upper()
            try:
                return self._send(200, self.runner.candles_payload(name), "application/octet-stream")
            except ValueError as error:
                return self._json(400, {"error": str(error)})
        return self._json(404, {"error": "Not found."})

    def do_POST(self):
        content_type = self.headers.get("Content-Type", "").split(";")[0].strip()
        if not self._host_ok() or not self._origin_ok() or content_type != "application/json":
            return self._json(403, {"error": "Not allowed."})
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 50000)
            payload = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/test":
                return self._json(200, self.runner.test_payload(payload))
            if self.path == "/api/box":
                return self._json(200, self.runner.box_payload(payload))
            if self.path == "/api/styles":
                return self._json(200, save_styles(payload))
        except ValueError as error:
            return self._json(400, {"error": str(error)})
        return self._json(404, {"error": "Not found."})


class OwnPortServer(ThreadingHTTPServer):
    # Refuse to share the port: on Windows the default lets two apps take the same port without an error.
    allow_reuse_address = False
    daemon_threads = True


def main():
    data, description, arrays = downloaded_bars.load_with_bars()
    strategy = load_strategy(STRATEGY_FILE)
    candles = downloaded_bars.chart_candles(arrays, len(data["h1"]["time"]))
    Handler.runner = TestRunner(data, description, strategy, candles)
    try:
        server = OwnPortServer(("127.0.0.1", PORT), Handler)
    except OSError:
        raise SystemExit(f"Port {PORT} is already in use. Close the other window and try again.") from None
    print(f"Strategy: {strategy.NAME}", flush=True)
    print(description["summary"], flush=True)
    print(f"Test chart: http://127.0.0.1:{PORT}/chart  (close this window to stop)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
