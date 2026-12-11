"""Hub: the link between the order page, GoldOrderBridge.dll and the MT5 EA GoldOrderEA.

Path of an order:  page -> hub (this file) -> shared block, then an event that wakes the EA -> DLL -> GoldOrderEA -> broker.
The page reads what GoldOrderEA writes every 250 ms (market.csv, trades.csv, bars.csv) through the hub.

Run:  python hub.py [config.json]      (or Start-Bridge-Hub.bat, which also opens the page)

- Serves the order page at http://127.0.0.1:8791 (index.html in this folder).
- GET  /api/live          price, this EA's trades, the candles
                          of the chart's period, the checks and the last answer, read at one moment. The order page does not use it: it asks for the parts below.
- POST /api/signal        {"side": "buy" or "sell", "volume": 0.01, "stop_distance": 10, "take_distance": 10}
                          0 means no stop or no take. The order goes out at the current price.
- POST /api/close         {"ticket": N} closes one open order of this EA at the market. The trading switch
                          does not stop a close.
- POST /api/parameters    volume, limits, the four triggers (run_demo, allow_demo, run_real, allow_real), and each checkbox confirms the account type you marked.
- GET  /api/market, /api/trades, /api/confirmation, /api/status, /api/parameters   the parts of /api/live.
Only this PC can reach it. The hub never sends an order by itself.
"""
import csv
import json
import math
import os
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bridge import (PARAM_NAMES, Bridge, BridgeError, DEFAULTS, REFUSAL_REASONS,
                    SIDE_BUY, SIDE_SELL)

from bridge4 import Bridge4

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_BODY = 4096
WATCH_EVERY = 0.5           # seconds between hub stamps and heartbeat checks
MAX_DISTANCE = 1000.0       # dollars: a sanity limit for a stop or a take
EXPECTED_EA_VERSION = 7     # GoldOrderEA's EA_VERSION: an older EA on the chart is reported on the page
MARKET_MAX_AGE = 3          # seconds: GoldOrderEA writes its files every 250 ms
TRADES_MAX_AGE = 3
BARS_MAX_AGE = 3
REQUIRED_MARKET = ("unix_utc", "bid", "ask", "last_tick_age_s", "demo")
PERIOD_LABELS = {1: "M1", 5: "M5", 15: "M15", 30: "M30", 60: "H1", 240: "H4",
                 1440: "D1", 10080: "W1", 43200: "MN1"}
CLOSE_VOLUME = 0.0          # a close is a signal with volume 0; the ticket goes in the stop field
MODE_NAMES = {1: "DEMO", 2: "REAL"}   # the account types that can run; 0 means nothing runs
TRIGGERS = ("run_demo", "allow_demo", "run_real", "allow_real")   # the toggle and the checkbox of each account type

# The broker's own answers, as MT5 reports them when it refuses an order or a close.
CLOSE_ALL_WAIT = 20.0      # seconds Close all waits for the EA to answer one close before it stops

BROKER_ERRORS = {
    10004: "the broker asked for a new price (requote): try again",
    10006: "the broker rejected the order",
    10013: "the broker says the request is invalid",
    10014: "the broker refused the volume (invalid volume)",
    10015: "the broker refused the price (invalid price)",
    10016: "the broker refused the stop or take: it is closer to the price than the broker allows (invalid stops)",
    10017: "trading is disabled for this account or symbol",
    10018: "the market is closed",
    10019: "not enough free margin for this order",
    10020: "the price changed: try again",
    10021: "there are no quotes for this symbol right now",
    10024: "too many requests: try again in a moment",
    10027: "AutoTrading is off in MT5: switch it on with the AutoTrading button",
    10030: "the broker does not accept this filling mode",
    10031: "no connection with the trade server",
    10036: "the position is already closed",
    10040: "the broker limits the number of open positions",
}

RULES = {
    "run_demo":          {"type": "bool", "label": "DEMO toggle"},
    "allow_demo":        {"type": "bool", "label": "DEMO checkbox: allow orders on this account"},
    "run_real":          {"type": "bool", "label": "REAL toggle"},
    "allow_real":        {"type": "bool", "label": "REAL checkbox: allow orders on this account"},
    # trading_enabled and environment are worked out from the four triggers, so they cannot be set from outside
    "volume":            {"type": "lots", "min": 0.01, "max": 1.0, "step": 0.01, "label": "Volume (lots)"},
    "max_volume":        {"type": "lots", "min": 0.01, "max": 1.0, "step": 0.01, "label": "Largest allowed volume (lots)"},
    "max_open_trades":   {"type": "int", "min": 1, "max": 10, "label": "Max open trades"},
    "max_daily_loss":    {"type": "money", "min": 1, "max": 10000, "label": "Max daily loss ($)"},
    "slippage_points":   {"type": "int", "min": 0, "max": 200, "label": "Slippage (points)"},
    # order_account is the account a checkbox recorded when it was ticked; it cannot be set from outside
}
SIGNAL_FIELDS = {"side", "volume", "stop_distance", "take_distance"}


def check_value(name, raw):
    """Returns (stored float, None) when valid, or (None, reason) when not."""
    rule = RULES[name]
    kind = rule["type"]
    if kind == "bool":
        if isinstance(raw, bool):
            return (1.0 if raw else 0.0), None
        if raw in (0, 1):
            return float(raw), None
        return None, "must be true or false"
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None, "must be a number"
    value = float(raw)
    if not math.isfinite(value):
        return None, "must be a finite number"
    if kind in ("int", "account") and value != int(value):
        return None, "must be a whole number"
    if value < rule["min"] or value > rule["max"]:
        return None, f"must be between {rule['min']} and {rule['max']}"
    if "step" in rule:
        units = round(value / rule["step"])
        if abs(units * rule["step"] - value) > 1e-9:
            return None, f"must be a multiple of {rule['step']}"
    return value, None


def validate(current, changes):
    """Merges changes into the current values and checks each field.

    Returns (merged_values, errors). When errors is not empty, nothing should be stored.
    """
    merged = dict(current)
    errors = {}
    if not isinstance(changes, dict):
        return merged, {"values": "must be an object of parameter names and values"}
    for name, raw in changes.items():
        if name not in RULES:
            errors[name] = "unknown parameter"
            continue
        value, problem = check_value(name, raw)
        if problem:
            errors[name] = problem
        else:
            merged[name] = value
    if "volume" not in errors and "max_volume" not in errors and merged["volume"] > merged["max_volume"]:
        errors["volume"] = "volume is larger than the largest allowed volume"
    return merged, errors


def check_signal(body, max_volume):
    """Checks an order from the page. Returns (clean, errors).

    A distance of 0 means no stop or no take. The hub has no minimum distance: the broker decides
    whether it accepts a stop or take, and its answer comes back on the page."""
    if not isinstance(body, dict):
        return None, {"body": "must be a JSON object"}
    errors = {name: "unknown field" for name in body if name not in SIGNAL_FIELDS}
    side = {"buy": SIDE_BUY, "sell": SIDE_SELL}.get(str(body.get("side", "")).lower())
    if side is None:
        errors["side"] = "must be buy or sell"
    volume, problem = check_value("volume", body.get("volume"))
    if problem:
        errors["volume"] = problem
    elif volume > max_volume:
        errors["volume"] = f"is larger than the largest allowed volume ({max_volume})"
    distances = {}
    for name in ("stop_distance", "take_distance"):
        raw = body.get(name, 0)
        if (isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw)
                or raw < 0 or raw > MAX_DISTANCE):
            errors[name] = f"must be a number of dollars from 0 (none) up to {MAX_DISTANCE:g}"
        else:
            distances[name] = float(raw)
    if errors:
        return None, errors
    return {"side": side, "volume": volume,
            "stop_distance": distances["stop_distance"], "take_distance": distances["take_distance"]}, {}


def latency(res):
    """Microseconds between the stages the EA stamped: hub write, EA read, order sent, confirmed."""
    stamps = {"written": res["written_us"], "read": res["read_us"],
              "sent": res["sent_us"], "confirmed": res["confirmed_us"]}
    stamps = {name: value for name, value in stamps.items() if value > 0}
    out = {}
    for a, b in (("written", "read"), ("read", "sent"), ("sent", "confirmed"), ("written", "confirmed")):
        if a in stamps and b in stamps:
            out[f"{a}_to_{b}_us"] = round(stamps[b] - stamps[a])
    return out


def clock_text(seconds):
    """HH:MM:SS of a clock value given in seconds (a server clock is passed in as if it were UTC)."""
    return datetime.fromtimestamp(int(seconds), timezone.utc).strftime("%H:%M:%S")


def utc_offset_text(seconds):
    """'UTC+3' or 'UTC+5:30' for an offset given in seconds."""
    sign = "+" if seconds >= 0 else "-"
    minutes = abs(int(seconds)) // 60
    hours, rest = divmod(minutes, 60)
    return f"UTC{sign}{hours}" + (f":{rest:02d}" if rest else "")


def _complete_rows(text):
    """The rows of a file GoldOrderEA writes. A last line without its line end is left out, because it may
    still be being written. An empty file raises ValueError: the EA is writing it right now."""
    if not text:
        raise ValueError("empty file")
    lines = text.splitlines(keepends=True)
    if not lines[-1].endswith("\n"):
        lines = lines[:-1]
    if not lines:
        raise ValueError("header not complete yet")
    return list(csv.DictReader(lines))


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"not a number: {value!r}")


def parse_market(text):
    """The newest price row as a dict of numbers (symbol and account_currency as text)."""
    rows = _complete_rows(text)
    if not rows:
        raise ValueError("no price row yet")
    out = {}
    for key, value in rows[-1].items():
        if key is None:
            continue
        out[key] = value if key in ("symbol", "account_currency") else _number(value)
    if any(key not in out for key in REQUIRED_MARKET):
        raise ValueError("price row is missing fields")
    out.setdefault("symbol", "")
    out.setdefault("account_currency", "")
    for key in ("server_time", "server_offset_s", "period_min", "ea_version", "ea_started", "account",
                "ea_trading"):
        out.setdefault(key, 0.0)     # written by newer GoldOrderEA builds only
    return out


def server_time(value):
    """MT5 server time as text. The server's wall-clock time is shown as it is; zero means no time."""
    seconds = int(float(value))
    if seconds <= 0:
        return None
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_trades(text):
    """(open rows, closed rows) of this EA's trades. Times are MT5 server time, as text and as seconds."""
    open_rows, closed_rows = [], []
    for row in _complete_rows(text):
        try:
            open_at = int(float(row["open_time"]))
            close_at = int(float(row["close_time"]))
            item = {
                "ticket": int(float(row["ticket"])),
                "side": row["side"],
                "lots": float(row["lots"]),
                "open_time": server_time(row["open_time"]),
                "open_at": open_at or None,
                "open_price": float(row["open_price"]),
                "stop_loss": float(row["stop_loss"]) or None,
                "take_profit": float(row["take_profit"]) or None,
                "close_time": server_time(row["close_time"]),
                "close_at": close_at or None,
                "close_price": float(row["close_price"]) or None,
                "profit": float(row["profit"]),
                "comment": row["comment"],
            }
        except (KeyError, ValueError, TypeError):
            continue
        state = row.get("state")
        if state == "OPEN":
            open_rows.append(item)
        elif state == "CLOSED":
            closed_rows.append(item)
    return open_rows, closed_rows


def parse_bars(text):
    """The candles GoldOrderEA wrote, oldest first: time in server seconds, then open, high, low, close."""
    out = []
    for row in _complete_rows(text):
        try:
            out.append({
                "time": int(float(row["bar_time"])),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
            })
        except (KeyError, ValueError, TypeError):
            continue
    return out


PLACED_STATUS = 1      # GoldOrderEA's codes in orders_results.csv: 1 placed (ST_PLACED), 5 closed (ST_CLOSED)
CLOSED_STATUS = 5


def local_time_text(seconds):
    """PC local time as text. GoldOrderEA writes UTC seconds; the orders list shows the PC clock."""
    return datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M:%S")


def _side_of(price, stop, take):
    """buy or sell from where the stop and take sit: GoldOrderEA puts the stop on the losing side."""
    if price and stop:
        if stop < price:
            return "buy"
        if stop > price:
            return "sell"
    if price and take:
        if take > price:
            return "buy"
        if take < price:
            return "sell"
    return "?"


def parse_placed(text):
    """The orders sent from this page, newest first. An order the page later closed shows 'closed here'
    and its close price. The side is worked out from the stop and take, which GoldOrderEA sets."""
    placed, closed = {}, {}
    for row in _complete_rows(text):
        try:
            status = int(float(row["status"]))
            ticket = int(float(row["ticket"]))
        except (KeyError, ValueError, TypeError):
            continue
        if ticket <= 0:
            continue
        if status == PLACED_STATUS:
            placed[ticket] = row
        elif status == CLOSED_STATUS:
            closed[ticket] = row
    out = []
    for ticket, row in placed.items():
        try:
            price = float(row["price"])
            stop = float(row["stop_loss"]) or None
            take = float(row["take_profit"]) or None
            placed_at = int(float(row["time_utc"]))
            lots = float(row["volume"])
        except (KeyError, ValueError, TypeError):
            continue
        item = {
            "ticket": ticket,
            "side": _side_of(price, stop, take),
            "lots": lots,
            "placed_at": placed_at,
            "placed_time": local_time_text(placed_at),
            "open_price": price,
            "stop_loss": stop,
            "take_profit": take,
            "result": "placed",
            "close_price": None,
            "close_time": None,
        }
        close_row = closed.get(ticket)
        if close_row is not None:
            try:
                item["result"] = "closed here"
                item["close_price"] = float(close_row["price"]) or None
                item["close_time"] = local_time_text(int(float(close_row["time_utc"])))
            except (KeyError, ValueError, TypeError):
                pass
        out.append(item)
    out.sort(key=lambda item: item["placed_at"], reverse=True)
    return out


def give_placed_states(placed, open_rows, closed_rows):
    """Sets each order sent from this page to open or closed, as MT5's list says. An order the page closed
    keeps 'closed here' and its close price."""
    open_tickets = {item["ticket"] for item in open_rows}
    closed_by_ticket = {item["ticket"]: item for item in closed_rows}
    for item in placed:
        if item["ticket"] in open_tickets:
            item["result"] = "open"
        elif item["ticket"] in closed_by_ticket and item["result"] != "closed here":
            item["result"] = "closed"
            item["close_price"] = closed_by_ticket[item["ticket"]]["close_price"]


def read_market(path):
    """The EA's latest price row as a dict, or None if the file cannot be read."""
    try:
        with open(path, encoding="ascii", errors="ignore", newline="") as f:
            return parse_market(f.read())
    except (OSError, ValueError):
        return None


class LiveFile:
    """One file that GoldOrderEA writes. Keeps the last reading that parsed, so a read that lands in the
    middle of an EA write does not blank the page."""

    def __init__(self, path, parse):
        self.path = path
        self.parse = parse
        self.stamp = None        # modification time of the file that was parsed last
        self.data = None         # what that file held
        self.lock = threading.Lock()

    def read(self):
        """Returns (data, age_seconds). data is None until the file has parsed once; age_seconds is None
        while the file is missing."""
        if not self.path:
            return None, None
        with self.lock:
            try:
                stamp = os.path.getmtime(self.path)
            except OSError:
                return self.data, None
            if stamp != self.stamp:
                parsed = self._parse_once()
                if parsed is not None:
                    self.data, self.stamp = parsed, stamp
            return self.data, time.time() - stamp

    def _parse_once(self):
        for attempt in range(2):
            try:
                with open(self.path, encoding="ascii", errors="ignore", newline="") as f:
                    return self.parse(f.read())
            except (OSError, ValueError):
                if attempt == 0:
                    time.sleep(0.03)     # the EA may be part-way through its write: try once more
        return None


def local_origin(origin, port):
    return origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")


def make_bridge(config):
    """Layout 4 (config "layout": 4) uses the shared block of SHARED-MEMORY-V4.md; anything else the layout-2 block."""
    if config.get("layout") == 4:
        return Bridge4(config["mapping_name"])
    return Bridge(config["mapping_name"])


class Hub:
    def __init__(self, config):
        self.config = config
        self.params_path = os.path.join(HERE, config["params_file"])
        self.market_max_age = config.get("market_max_age_seconds", MARKET_MAX_AGE)
        self.trades_max_age = config.get("trades_max_age_seconds", TRADES_MAX_AGE)
        self.bars_max_age = config.get("bars_max_age_seconds", BARS_MAX_AGE)
        self._market = LiveFile(config.get("market_file"), parse_market)
        self._trades = LiveFile(config.get("trades_file"), parse_trades)
        self._bars = LiveFile(config.get("bars_file"), parse_bars)
        self._placed = LiveFile(config.get("results_file"), parse_placed)
        self.timeout = config["heartbeat_timeout_seconds"]
        self.lock = threading.Lock()
        self.bridge = make_bridge(config)
        self.seen_heartbeat = None
        self.heartbeat_changed_at = None
        self.version, self.values = self._restore()
        self.closing = None    # the last Close all: running, total, done, and each answer

    # The file paths can be changed after start-up (the tests do this): each change starts a fresh reader.
    @property
    def market_path(self):
        return self._market.path

    @market_path.setter
    def market_path(self, path):
        self._market = LiveFile(path, parse_market)

    @property
    def trades_path(self):
        return self._trades.path

    @trades_path.setter
    def trades_path(self, path):
        self._trades = LiveFile(path, parse_trades)

    @property
    def bars_path(self):
        return self._bars.path

    @bars_path.setter
    def bars_path(self, path):
        self._bars = LiveFile(path, parse_bars)

    @property
    def results_path(self):
        return self._placed.path

    @results_path.setter
    def results_path(self, path):
        self._placed = LiveFile(path, parse_placed)

    # ---- startup and saving -----------------------------------------------
    def _restore(self):
        block_version, block_values = self.bridge.read_params()
        values = dict(DEFAULTS)
        version = block_version
        try:
            with open(self.params_path, encoding="utf-8") as f:
                saved = json.load(f)
            merged, errors = validate(values, {name: value for name, value in saved["values"].items() if name in RULES})
            if errors:
                print(f"saved parameters rejected, using defaults: {errors}", flush=True)
            else:
                values, version = merged, int(saved["version"])
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError) as exc:
            print(f"parameters file unreadable, using defaults: {exc!r}", flush=True)
        for name in TRIGGERS:
            values[name] = 0.0
        # Every start marks DEMO, so the page starts in the same state each time. REAL is never marked at start.
        values["run_demo"] = 1.0
        values["allow_demo"] = 1.0
        values["environment"] = 1.0
        values["trading_enabled"] = 1.0
        values["order_account"] = 0.0          # not used: the person marks the account, the hub does not check it
        changed = any(abs(values[name] - block_values[name]) > 1e-12 for name in PARAM_NAMES)
        if changed and version <= block_version:
            version = block_version + 1          # so the EA sees the change
        self.bridge.restore_params(values, version)
        print(f"trading is {'ON' if values['trading_enabled'] >= 0.5 else 'OFF'} (parameters v{version})",
              flush=True)
        return version, values

    def _save(self):
        tmp = self.params_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": self.version, "values": self.values}, f, indent=2)
        os.replace(tmp, self.params_path)

    def _write(self, merged):
        """Publishes values with the next version and saves them. The caller holds the lock."""
        version = self.bridge.publish_params(merged)
        self.values, self.version = merged, version
        self._save()
        return version

    # ---- parameters and the switch ----------------------------------------
    def update(self, changes):
        with self.lock:
            merged, errors = validate(self.values, changes)
            if errors:
                return None, errors
            merged, errors = self.apply_triggers(self.values, merged, changes)
            if errors:
                return None, errors
            version = self._write(merged)
            return version, dict(merged)

    def parameters(self):
        with self.lock:
            return {"version": self.version, "values": dict(self.values), "rules": RULES}

    # ---- the files GoldOrderEA writes -------------------------------------
    def market_snapshot(self):
        """The EA's latest price row. fresh is False when the row is older than market_max_age seconds
        (MT5 or GoldOrderEA has stopped). The keys are missing until a row has been read."""
        row, _ = self._market.read()
        if row is None:
            return {"fresh": False}
        age = time.time() - row["unix_utc"]
        period = int(row["period_min"])
        return {
            "fresh": age <= self.market_max_age,
            "age_seconds": round(age, 1),
            "symbol": row["symbol"],
            "bid": row["bid"],
            "ask": row["ask"],
            "last_tick_age_s": row["last_tick_age_s"],
            "demo": row["demo"] >= 0.5,
            "account_currency": row["account_currency"],
            "account": int(row["account"]) or None,
            "ea_trading": row["ea_trading"] >= 0.5,
            "server_time": int(row["server_time"]) or None,
            "server_offset_seconds": int(row["server_offset_s"]),
            "period_minutes": period,
            "period": PERIOD_LABELS.get(period, f"{period} min"),
            "ea_version": int(row["ea_version"]),
            "ea_started": int(row["ea_started"]) or None,
        }

    def trades_snapshot(self):
        """This EA's open trades and latest closed trades, as MT5 reports them (server time), and the orders
        sent from this page with the state MT5 gives each one."""
        data, age = self._trades.read()
        open_rows, closed_rows = data if data is not None else ([], [])
        fresh = data is not None and age is not None and age <= self.trades_max_age
        placed = [dict(item) for item in (self._placed.read()[0] or [])]
        if fresh:
            give_placed_states(placed, open_rows, closed_rows)
        return {"fresh": fresh, "age_seconds": None if age is None else round(age, 1),
                "open": open_rows, "closed": closed_rows, "time_zone": "MT5 server time",
                "placed": placed}

    def bars_snapshot(self):
        """The candles of the chart's period, oldest first."""
        items, age = self._bars.read()
        fresh = items is not None and age is not None and age <= self.bars_max_age
        return {"fresh": fresh, "age_seconds": None if age is None else round(age, 1),
                "items": items or []}

    # ---- orders and closes ------------------------------------------------
    def send_signal(self, body):
        """Returns (http_status, payload). The order goes to the account type the person marked. GoldOrderEA takes it
        at once and sends it to whichever account MT5 is logged into. The hub does not check that account."""
        with self.lock:
            if self._is_closing():
                return 409, {"error": "the orders are being closed: wait until they are all closed"}
            clean, errors = check_signal(body, self.values["max_volume"])
            if errors:
                return 400, {"errors": errors}
            if self.values["trading_enabled"] < 0.5:
                return 409, {"error": "Nothing is marked: switch on the DEMO or REAL toggle and tick its checkbox."}
            if self.bridge.status()["signal_pending"]:
                return 409, {"error": "the previous order has not been taken by the EA yet"}
            signal_id = self.bridge.publish_signal(clean["side"], clean["volume"],
                                                   clean["stop_distance"], clean["take_distance"])
            return 200, {"signal_id": signal_id, "side": body["side"].lower(), "volume": clean["volume"],
                         "stop_distance": clean["stop_distance"], "take_distance": clean["take_distance"]}

    def apply_triggers(self, old, merged, changes):
        """Works the four triggers out into the account type that is marked. Returns (values, errors).

        Turning on any trigger of one account type turns off both triggers of the other. An account type is marked
        only while its toggle and its checkbox are both on. The hub does not check the account MT5 is logged into:
        the person marks it."""
        on_now = [name for name in TRIGGERS if name in changes and merged[name] >= 0.5]
        kinds = {name.split("_", 1)[1] for name in on_now}
        if len(kinds) > 1:
            return None, {"triggers": "turn on one account type at a time"}
        for kind in kinds:
            other = "real" if kind == "demo" else "demo"
            merged[f"run_{other}"] = 0.0
            merged[f"allow_{other}"] = 0.0
        if merged["run_demo"] >= 0.5 and merged["allow_demo"] >= 0.5:
            environment = 1
        elif merged["run_real"] >= 0.5 and merged["allow_real"] >= 0.5:
            environment = 2
        else:
            environment = 0
        merged["environment"] = float(environment)
        merged["trading_enabled"] = 1.0 if environment else 0.0
        return merged, {}

    def close_order(self, body):
        """Returns (http_status, payload). A close is a signal with volume 0; the ticket goes in the stop
        field. The trading switch does not stop a close: it only stops new trades."""
        with self.lock:
            ticket = body.get("ticket") if isinstance(body, dict) else None
            if isinstance(ticket, bool) or not isinstance(ticket, int) or ticket <= 0:
                return 400, {"errors": {"ticket": "must be the ticket number of an open order"}}
            if self._is_closing():
                return 409, {"error": "the orders are being closed: wait until they are all closed"}
            return self._send_close(ticket)

    def _is_closing(self):
        """True while a Close all is running. Call with self.lock held."""
        return self.closing is not None and self.closing["running"]

    def _send_close(self, ticket):
        """Sends one close to the EA. Call with self.lock held."""
        if self.bridge.status()["signal_pending"]:
            return 409, {"error": "the previous order has not been taken by the EA yet"}
        signal_id = self.bridge.publish_signal(SIDE_BUY, CLOSE_VOLUME, float(ticket), 0.0)
        return 200, {"signal_id": signal_id, "close_ticket": ticket}

    # ---- Close all ----------------------------------------------------------
    # The bridge carries one signal at a time, so the orders are closed one after another: each close waits
    # for the EA's answer before the next is sent. The list is the open-order list the page shows.
    def close_all(self):
        """Starts closing every open order on the list. Returns (http_status, payload)."""
        with self.lock:
            if self._is_closing():
                return 409, {"error": "the orders are already being closed"}
            snap = self.trades_snapshot()
            if not snap["fresh"]:
                return 409, {"error": "no current list of open orders from MT5. Attach GoldOrderEA to the chart."}
            tickets = [item["ticket"] for item in snap["open"]]
            if not tickets:
                return 409, {"error": "there are no open orders to close"}
            self.closing = {"running": True, "total": len(tickets), "done": 0, "results": []}
        threading.Thread(target=self._close_each, args=(tickets,), daemon=True).start()
        return 200, {"total": len(tickets), "tickets": tickets}

    def closing_snapshot(self):
        """Progress of the last Close all: whether it is running, how many are done, and each answer."""
        with self.lock:
            if self.closing is None:
                return {"running": False, "total": 0, "done": 0, "results": []}
            return {"running": self.closing["running"], "total": self.closing["total"],
                    "done": self.closing["done"], "results": [dict(r) for r in self.closing["results"]]}

    def _close_each(self, tickets):
        stopped = False
        for ticket in tickets:
            if stopped:
                outcome = {"ticket": ticket, "status": "not tried", "reason": "stopped after an earlier close"}
            else:
                try:
                    outcome = self._close_and_wait(ticket)
                except BridgeError as exc:
                    outcome = {"ticket": ticket, "status": "no answer", "reason": str(exc)}
                stopped = outcome["status"] in ("no answer", "not sent")
            with self.lock:
                self.closing["results"].append(outcome)
                if outcome["status"] != "not tried":
                    self.closing["done"] += 1
        with self.lock:
            self.closing["running"] = False

    def _close_and_wait(self, ticket):
        """Sends one close and waits up to CLOSE_ALL_WAIT seconds for the EA's answer to it."""
        deadline = time.monotonic() + CLOSE_ALL_WAIT
        while self.bridge.status()["signal_pending"]:      # the EA has not taken the previous signal yet
            if time.monotonic() > deadline:
                return {"ticket": ticket, "status": "no answer", "reason": "the EA did not take the previous signal"}
            time.sleep(0.1)
        with self.lock:
            code, payload = self._send_close(ticket)
        if code != 200:
            return {"ticket": ticket, "status": "not sent", "reason": payload.get("error", "refused")}
        signal_id = payload["signal_id"]
        deadline = time.monotonic() + CLOSE_ALL_WAIT
        while time.monotonic() < deadline:
            answer = self.confirmation()
            if answer.get("signal_id") == signal_id:
                return {"ticket": ticket, "status": answer["status"],
                        "reason": answer.get("reason", answer["status"])}
            time.sleep(0.1)
        return {"ticket": ticket, "status": "no answer", "reason": "the EA did not answer in time"}

    def confirmation(self):
        res = self.bridge.read_result()
        if res is None:
            return {"status": "none", "message": "the EA has not handled an order yet"}
        out = {
            "signal_id": res["id"], "status": res["status"], "time_utc": res["when"],
            "ticket": res["ticket"] or None, "volume": res["volume"] or None,
            "stop_loss": res["sl"] or None, "take_profit": res["tp"] or None,
            "fill_price": res["price"] or None,
        }
        if res["status_code"] == 2:
            out["reason"] = REFUSAL_REASONS.get(res["code"], f"refusal code {res['code']}")
        if res["status_code"] == 3:
            out["mt5_error_code"] = res["code"] or None
            out["reason"] = BROKER_ERRORS.get(res["code"], f"the broker refused the order (MT5 error {res['code']})")
        if res["status_code"] == 4:
            out["reason"] = "placed, but the stop, take or volume differs from what was sent: check the trade in MT5"
        out["latency"] = latency(res)
        return out

    # ---- the page's live view ---------------------------------------------
    def _checks(self, connected, heartbeat_age, market, trades, bars, trading_on, waiting, result, offset):
        """The checks the order page presents. Each is ok, wait, problem or info, with the reason in words."""
        out = []

        def add(name, state, text):
            out.append({"name": name, "state": state, "text": text})

        period = market.get("period") or "the chart period"
        add("Hub", "ok", f"running on http://{self.config['host']}:{self.config['port']}")
        if connected:
            add("MT5 EA connected", "ok", f"heartbeat seen {heartbeat_age} s ago")
        else:
            add("MT5 EA connected", "problem", "not seen: attach GoldOrderEA4B to a gold chart (XAUUSD...) and keep MT5 open")
        if "ea_version" not in market:
            add("GoldOrderEA version", "wait", "waiting for the first file from the EA")
        elif market["ea_version"] >= EXPECTED_EA_VERSION:
            started = market.get("ea_started")
            detail = f", started {clock_text(started + offset)} MT5 time" if started else ""
            add("GoldOrderEA version", "ok", f"version {market['ea_version']}{detail}")
        else:
            add("GoldOrderEA version", "problem",
                f"MT5 runs an older GoldOrderEA (version {market['ea_version']}, this page needs "
                f"{EXPECTED_EA_VERSION}): remove it from the chart and attach it again")
        if market.get("fresh"):
            add("Price from MT5", "ok",
                f"bid {market['bid']:.2f}, ask {market['ask']:.2f}, updated {market['age_seconds']} s ago")
        elif "bid" in market:
            add("Price from MT5", "problem", f"no new price for {market['age_seconds']} s: MT5 or GoldOrderEA has stopped")
        else:
            add("Price from MT5", "problem", "no price file yet: attach GoldOrderEA and keep MT5 open")
        if trades["fresh"]:
            add("Trade list from MT5", "ok",
                f"{len(trades['open'])} open, {len(trades['closed'])} closed, updated {trades['age_seconds']} s ago")
        elif trades["age_seconds"] is None:
            add("Trade list from MT5", "problem",
                "no trades.csv: the EA on the chart is older than this page (see GoldOrderEA version)")
        else:
            add("Trade list from MT5", "problem",
                f"trade list is {trades['age_seconds']} s old: MT5 or GoldOrderEA has stopped writing it")
        items = bars["items"]
        if bars["fresh"] and items:
            add("Chart candles", "ok",
                f"{len(items)} candles of {period}, newest {clock_text(items[-1]['time'])} MT5 time, "
                f"updated {bars['age_seconds']} s ago")
        elif bars["fresh"]:
            add("Chart candles", "wait", "no candles yet: MT5 is still loading the chart history")
        elif bars["age_seconds"] is None:
            add("Chart candles", "problem",
                "no bars.csv: the EA on the chart is older than this page (see GoldOrderEA version)")
        else:
            add("Chart candles", "problem",
                f"candles are {bars['age_seconds']} s old: MT5 or GoldOrderEA has stopped writing them")
        if waiting is None:
            add("Order waiting for MT5", "ok", "nothing waiting")
        else:
            wait_text = "waiting" if waiting["seconds"] is None else f"waiting {waiting['seconds']} s"
            add("Order waiting for MT5", "wait", f"signal {waiting['signal_id']} is {wait_text} for the EA")
        if result["status"] == "none":
            add("Last order or close", "info", "none yet")
        elif result["status"] in ("placed", "closed"):
            add("Last order or close", "ok", f"{result['status']}: ticket {result.get('ticket')}")
        else:
            add("Last order or close", "problem", f"{result['status']}: {result.get('reason', 'not done')}")
        add("MT5 clock", "info", f"MT5 server time {clock_text(time.time() + offset)}, {utc_offset_text(offset)} from GMT")
        return out

    def orders_view(self, limit=50):
        """The orders for the chart: every open trade of this EA, and the newest closed ones (limit). Times are MT5
        server seconds, the same clock as the candles. Prices and profit are as MT5 reports them."""
        trades = self.trades_snapshot()
        market = self.market_snapshot()

        def record(item, state):
            return {"ticket": item["ticket"], "side": item["side"], "lots": item["lots"], "state": state,
                    "open_at": item["open_at"], "open_price": item["open_price"], "stop_loss": item["stop_loss"],
                    "take_profit": item["take_profit"], "close_at": item["close_at"],
                    "close_price": item["close_price"], "profit": item["profit"], "comment": item["comment"]}

        newest_closed = sorted(trades["closed"], key=lambda item: item["close_at"] or 0, reverse=True)[:limit]
        with self.lock:
            environment = int(self.values["environment"]) if self.values["trading_enabled"] >= 0.5 else 0
        return {
            "now_utc": round(time.time(), 1),
            "server_offset_seconds": market.get("server_offset_seconds", 0),
            "marked": MODE_NAMES.get(environment),
            "symbol": market.get("symbol") or None,
            "trades_fresh": trades["fresh"],
            "account": market.get("account"),
            "account_is_demo": market.get("demo"),
            "orders": [record(item, "open") for item in trades["open"]]
                      + [record(item, "closed") for item in newest_closed],
        }

    def live(self):
        """Everything the order page shows, read at one moment, with the checks it presents."""
        market = self.market_snapshot()
        trades = self.trades_snapshot()
        bars = self.bars_snapshot()
        st = self.bridge.status()
        now = time.monotonic()
        with self.lock:
            trading_on = self.values["trading_enabled"] >= 0.5
        connected = self.heartbeat_changed_at is not None and now - self.heartbeat_changed_at < self.timeout
        heartbeat_age = None if self.heartbeat_changed_at is None else round(now - self.heartbeat_changed_at, 1)
        waiting = None
        if st["signal_pending"]:
            sig = self.bridge.read_signal()
            seconds = max(0, int(time.time()) - sig["created"]) if sig["created"] else None
            waiting = {"signal_id": sig["id"], "seconds": seconds}
        result = self.confirmation()
        offset = market.get("server_offset_seconds", 0)
        if result.get("time_utc"):
            result["answered_server"] = clock_text(result["time_utc"] + offset)
        checks = self._checks(connected, heartbeat_age, market, trades, bars, trading_on, waiting, result, offset)
        return {
            "now_utc": round(time.time(), 1),
            "symbol": market.get("symbol") or None,
            "period": market.get("period"),
            "server_offset_seconds": offset,
            "market": market,
            "trades": trades,
            "bars": bars,
            "ea": {"connected": connected, "heartbeat_age_seconds": heartbeat_age},
            "trading_on": trading_on,
            "waiting": waiting,
            "last_result": result,
            "checks": checks,
        }

    # ---- liveness ---------------------------------------------------------
    def watch_heartbeat(self):
        """Records when the EA's heartbeat last changed."""
        now = time.monotonic()
        beat = self.bridge.status()["heartbeat"]
        if self.seen_heartbeat is not None and beat != self.seen_heartbeat:
            self.heartbeat_changed_at = now
        self.seen_heartbeat = beat

    def watch_forever(self):
        while True:
            try:
                self.bridge.touch_hub()        # tells the EA the hub is running
                self.watch_heartbeat()
            except Exception as exc:           # keep the loop running; say what failed
                print(f"watch error: {exc!r}", flush=True)
            time.sleep(WATCH_EVERY)

    def status(self):
        st = self.bridge.status()
        market = self.market_snapshot()
        now = time.monotonic()
        connected = (self.heartbeat_changed_at is not None
                     and now - self.heartbeat_changed_at < self.timeout)
        with self.lock:
            return {
                "mapping": self.config["mapping_name"],
                "bridge": {
                    "connected": connected,
                    "heartbeat": st["heartbeat"],
                    "last_heartbeat_seconds_ago": None if self.heartbeat_changed_at is None
                                                  else round(now - self.heartbeat_changed_at, 1),
                    "ack_id": st["ack"],
                    "signal_id": st["signal_id"],
                    "signal_pending": st["signal_pending"],
                },
                "trading_on": self.values["trading_enabled"] >= 0.5,
                "market": market,
                "parameters": {"version": self.version, "values": dict(self.values)},
                "block": {"layout": st["layout"], "param_version": st["param_version"],
                          "hub_age_seconds": st["hub_age"]},
            }


def make_handler():
    class Handler(BaseHTTPRequestHandler):
        body_read = False       # set per request in parse_request: a POST's body was read off the connection

        def parse_request(self):
            self.body_read = False
            return super().parse_request()

        def _keep_open(self):
            """HTTP/1.1 keeps the connection for the next request only when no body was left unread on it."""
            if self.command == "POST" and not self.body_read:
                self.close_connection = True
                self.send_header("Connection", "close")

        def _json(self, code, body):
            data = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self._keep_open()
            self.end_headers()
            self.wfile.write(data)

        def _page(self):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _local_host(self):
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self):
            hub = self.server.hub
            if not self._local_host():
                return self._json(403, {"error": "local requests only"})
            if self.path in ("/", "/index.html"):
                return self._page()
            if self.path == "/api/live":
                return self._json(200, hub.live())
            if self.path == "/api/status":
                return self._json(200, hub.status())
            if self.path == "/api/market":
                return self._json(200, hub.market_snapshot())
            if self.path == "/api/trades":
                return self._json(200, hub.trades_snapshot())
            if self.path == "/api/parameters":
                return self._json(200, hub.parameters())
            if self.path == "/api/confirmation":
                return self._json(200, hub.confirmation())
            if self.path == "/api/close_all":
                return self._json(200, hub.closing_snapshot())
            if self.path == "/api/orders":
                return self._json(200, hub.orders_view())
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            hub = self.server.hub
            port = self.server.server_address[1]
            if not self._local_host():
                return self._json(403, {"error": "local requests only"})
            origin = self.headers.get("Origin")
            if origin is not None and not local_origin(origin, port):
                return self._json(403, {"error": "cross-site requests are refused"})
            if self.path not in ("/api/parameters", "/api/signal", "/api/close", "/api/close_all"):
                return self._json(404, {"error": "not found"})
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._json(415, {"error": "send JSON (Content-Type: application/json)"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._json(400, {"error": "bad Content-Length"})
            if length <= 0 or length > MAX_BODY:
                return self._json(400, {"error": "body must be 1 to 4096 bytes"})
            raw = self.rfile.read(length)
            self.body_read = True
            try:
                body = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"error": "body is not valid JSON"})

            if self.path == "/api/signal":
                try:
                    code, payload = hub.send_signal(body)
                except BridgeError as exc:
                    code, payload = 500, {"error": str(exc)}
                return self._json(code, payload)

            if self.path == "/api/close":
                try:
                    code, payload = hub.close_order(body)
                except BridgeError as exc:
                    code, payload = 500, {"error": str(exc)}
                return self._json(code, payload)

            if self.path == "/api/close_all":
                try:
                    code, payload = hub.close_all()
                except BridgeError as exc:
                    code, payload = 500, {"error": str(exc)}
                return self._json(code, payload)

            if not isinstance(body, dict) or "values" not in body:
                return self._json(400, {"error": 'body must be {"values": {...}}'})
            try:
                version, values = hub.update(body["values"])
            except BridgeError as exc:
                return self._json(500, {"error": str(exc)})
            if version is None:
                return self._json(400, {"errors": values})
            return self._json(200, {"version": version, "values": values})

        def log_message(self, fmt, *args):
            return

    return Handler


def main():
    cfg_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "config.json")
    with open(cfg_path, encoding="utf-8") as f:
        config = json.load(f)
    hub = Hub(config)
    threading.Thread(target=hub.watch_forever, daemon=True).start()
    server = ThreadingHTTPServer((config["host"], config["port"]), make_handler())
    server.hub = hub
    print(f"order hub on http://{config['host']}:{config['port']}  mapping={config['mapping_name']}",
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
