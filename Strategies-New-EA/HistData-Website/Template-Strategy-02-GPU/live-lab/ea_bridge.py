"""Trade on the signal of the bridge EA, read from the bridge file it writes.

The EA is quantum-xauusd/bridge/Quantum_XAUUSD_Bridge.mq5, attached to a chart. It
does not trade. Once per bar it appends one row to the file QGST_Bridge_<symbol>.csv
in the terminal's Common/Files folder: its signal after its volatility filter, its
stop and target distances, and its trailing distance. This script reads the new rows
and acts on them. It does not work out the signal itself.

  - A buy or sell row opens one market order with the EA's stop and target, when the
    market is open, the row was written as the bar opened, and fewer than --max-open
    of our positions are open.
  - Each open position's stop follows the EA's trailing distance once the EA's
    activation distance is reached. The stop only moves towards profit, at most
    every --trail-every seconds, as the EA does.

Dry run is the default: each order is checked with order_check and never sent.
--live sends orders, and only to a demo account unless --allow-real is also given.

    python -B live-lab/ea_bridge.py --symbol XAUUSDm
    python -B live-lab/ea_bridge.py --symbol XAUUSDm --live --lots 0.01
"""

import argparse
import csv
import datetime as dt
import os
import sys
import time
from pathlib import Path

try:
    import MetaTrader5 as mt5
except ImportError:
    sys.exit("The MetaTrader5 package is not installed for this Python.")

PROJECT = Path(__file__).resolve().parent.parent
COMMON_FILES = Path(os.environ.get("APPDATA", "")) / "MetaQuotes" / "Terminal" / "Common" / "Files"
DEFAULT_LOG = PROJECT / "ea-log" / "bridge-actions.csv"
LOG_COLUMNS = ["seen_utc", "action", "bar_time", "side", "volume", "price", "sl", "tp",
               "ticket", "retcode", "detail"]
BAR_FORMAT = "%Y.%m.%d %H:%M:%S"
DONE_CODES = (0, 10009)     # order_check gives 0 when the request passes; 10009 = done
FILL_FOK, FILL_IOC = 1, 2   # bits of the symbol's filling_mode (the MQL5 values)


def stamp(ts=None):
    """A Unix time as 'YYYY-MM-DD HH:MM:SS' in UTC."""
    ts = time.time() if ts is None else ts
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def bar_seconds(text):
    """A bar time from the bridge file (server clock), in seconds on the same clock as the ticks."""
    return dt.datetime.strptime(text, BAR_FORMAT).replace(tzinfo=dt.timezone.utc).timestamp()


def read_new_lines(path, position):
    """The complete lines written after `position`, and the position after them."""
    if not path.exists():
        return [], position
    size = path.stat().st_size
    if size < position:                 # the file was started again
        position = 0
    if size == position:
        return [], position
    with open(path, "rb") as handle:
        handle.seek(position)
        data = handle.read(size - position)
    end = data.rfind(b"\n")
    if end < 0:                         # the last line is still being written
        return [], position
    text = data[: end + 1].decode("ascii", errors="replace")
    lines = [line.rstrip("\r") for line in text.split("\n") if line.strip()]
    return lines, position + end + 1


def parse_row(fields):
    """One bridge row, from its named fields, as the values the trading code uses."""
    return {
        "bar_time": fields["bar_time"],
        "bar_ts": bar_seconds(fields["bar_time"]),
        "ok": fields["status"] == "ok",
        "signal": fields["ea_signal"],
        "market_open": fields["market_open"] == "1",
        "sl_distance": float(fields["sl_distance"]),
        "tp_distance": float(fields["tp_distance"]),
        "trail_distance": float(fields["trail_distance"]),
        "activation_distance": float(fields["activation_distance"]),
        "min_stop_distance": float(fields["min_stop_distance"]),
        "atr": float(fields["atr"]),
    }


def volume_ok(volume, info):
    if volume < info.volume_min or volume > info.volume_max:
        return False
    steps = volume / info.volume_step
    return abs(steps - round(steps)) < 1e-6


def filling_for(info):
    """The order filling type the symbol accepts: IOC, then FOK, else RETURN."""
    if info.filling_mode & FILL_IOC:
        return mt5.ORDER_FILLING_IOC
    if info.filling_mode & FILL_FOK:
        return mt5.ORDER_FILLING_FOK
    return mt5.ORDER_FILLING_RETURN


def entry_plan(bar, tick, info, lots, now_server, max_age, open_count, max_open, handled_bar):
    """The market order for this bar, or (None, reason) when the bar does not trigger one."""
    if not bar["ok"]:
        return None, "the EA had no data for this bar"
    if not bar["market_open"]:
        return None, "market closed"
    age = now_server - bar["bar_ts"]
    if age > max_age:
        return None, f"row is {age:.0f} s old (limit {max_age:.0f} s)"
    if handled_bar == bar["bar_ts"]:
        return None, "this bar was already handled"
    if open_count >= max_open:
        return None, f"{open_count} open, limit {max_open}"
    if not volume_ok(lots, info):
        return None, f"{lots} lots is outside the broker's volume limits or step"
    if bar["sl_distance"] < bar["min_stop_distance"]:
        return None, "stop is closer than the broker's minimum"
    digits = info.digits
    if bar["signal"] == "buy":
        price = tick.ask
        sl, tp = price - bar["sl_distance"], price + bar["tp_distance"]
        order_type = mt5.ORDER_TYPE_BUY
    else:
        price = tick.bid
        sl, tp = price + bar["sl_distance"], price - bar["tp_distance"]
        order_type = mt5.ORDER_TYPE_SELL
    plan = {"side": bar["signal"], "type": order_type, "volume": lots,
            "price": round(price, digits), "sl": round(sl, digits), "tp": round(tp, digits),
            "bar_time": bar["bar_time"], "bar_ts": bar["bar_ts"]}
    return plan, "ok"


def trail_moves(positions, bar, tick, info):
    """Stop moves for our open positions, from the EA's trailing distance in this bar's row."""
    moves = []
    for p in positions:
        is_buy = p.type == mt5.POSITION_TYPE_BUY
        price = tick.bid if is_buy else tick.ask
        if is_buy and price < p.price_open + bar["activation_distance"]:
            continue
        if not is_buy and price > p.price_open - bar["activation_distance"]:
            continue
        if abs(price - p.price_open) < 0.3 * bar["atr"]:
            continue
        if is_buy:
            proposed = tick.bid - bar["trail_distance"]
            if proposed <= p.sl or tick.bid - proposed < bar["min_stop_distance"]:
                continue
        else:
            proposed = tick.ask + bar["trail_distance"]
            if (p.sl and proposed >= p.sl) or proposed - tick.ask < bar["min_stop_distance"]:
                continue
        proposed = round(proposed, info.digits)
        if abs(proposed - p.sl) < 3 * info.point:
            continue
        moves.append({"ticket": p.ticket, "sl": proposed, "tp": p.tp,
                      "side": "buy" if is_buy else "sell", "price": price})
    return moves


def entry_request(symbol, plan, info, magic, deviation):
    return {"action": mt5.TRADE_ACTION_DEAL, "symbol": symbol, "volume": plan["volume"],
            "type": plan["type"], "price": plan["price"], "sl": plan["sl"], "tp": plan["tp"],
            "deviation": deviation, "magic": magic, "comment": "PY bridge",
            "type_time": mt5.ORDER_TIME_GTC, "type_filling": filling_for(info)}


def stop_request(symbol, move):
    return {"action": mt5.TRADE_ACTION_SLTP, "symbol": symbol, "position": move["ticket"],
            "sl": move["sl"], "tp": move["tp"]}


class ActionLog:
    """Appends one row per action to the log CSV, and prints it."""

    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not path.exists() or path.stat().st_size == 0
        self.handle = open(path, "a", newline="", encoding="utf-8")
        self.writer = csv.DictWriter(self.handle, fieldnames=LOG_COLUMNS)
        if is_new:
            self.writer.writeheader()
            self.handle.flush()

    def write(self, action, **values):
        row = {column: "" for column in LOG_COLUMNS}
        row.update(values)
        row["seen_utc"] = stamp()
        row["action"] = action
        self.writer.writerow(row)
        self.handle.flush()
        line = (f"{row['seen_utc']}  {action:<8} {row['side']} {row['volume']} @ {row['price']}  "
                f"sl {row['sl']}  tp {row['tp']}  {row['detail']}")
        print(line.rstrip(), flush=True)

    def close(self):
        self.handle.close()


def send(request, live, log, **details):
    """Check the request. Send it only when live; otherwise say what would have been sent."""
    check = mt5.order_check(request)
    if check is None or check.retcode not in DONE_CODES:
        code = check.retcode if check is not None else mt5.last_error()
        text = check.comment if check is not None else ""
        log.write("refused", **{**details, "retcode": code, "detail": f"order_check {code} {text}".strip()})
        return False
    if not live:
        log.write("dry_run", **{**details, "detail": "checked, not sent"})
        return False
    result = mt5.order_send(request)
    if result is not None and result.retcode == mt5.TRADE_RETCODE_DONE:
        log.write("sent", **{**details, "retcode": result.retcode, "detail": result.comment})
        return True
    code = result.retcode if result is not None else mt5.last_error()
    text = result.comment if result is not None else ""
    log.write("failed", **{**details, "retcode": code, "detail": f"order_send {code} {text}".strip()})
    return False


class Bridge:
    """Keeps the state between rows and acts on each one."""

    def __init__(self, args, info, log):
        self.args = args
        self.info = info
        self.log = log
        self.header = None
        self.latest = None
        self.handled_bar = None
        self.last_trail = 0.0
        self.period = args.timeframe_minutes * 60

    def ours(self):
        return [p for p in mt5.positions_get(symbol=self.args.symbol) or ()
                if p.magic == self.args.magic]

    def note(self, line):
        """Keep the latest row without acting on it (rows that were already in the file)."""
        if line.startswith("bar_time,"):
            self.header = next(csv.reader([line]))
        elif self.header is not None:
            try:
                self.latest = parse_row(dict(zip(self.header, next(csv.reader([line])))))
            except (KeyError, ValueError):
                pass

    def feed(self, line, tick):
        """Act on one new line of the bridge file."""
        if line.startswith("bar_time,"):
            self.header = next(csv.reader([line]))
            return
        if self.header is None:
            return
        try:
            bar = parse_row(dict(zip(self.header, next(csv.reader([line])))))
        except (KeyError, ValueError, StopIteration) as error:
            self.log.write("bad_row", detail=str(error)[:200])
            return
        self.latest = bar
        if bar["signal"] not in ("buy", "sell"):
            return
        plan, reason = entry_plan(bar, tick, self.info, self.args.lots, tick.time, self.args.max_age,
                                  len(self.ours()), self.args.max_open, self.handled_bar)
        if plan is None:
            self.log.write("skip", bar_time=bar["bar_time"], side=bar["signal"], detail=reason)
            return
        self.handled_bar = plan["bar_ts"]
        request = entry_request(self.args.symbol, plan, self.info, self.args.magic, self.args.deviation)
        details = {key: plan[key] for key in ("bar_time", "side", "volume", "price", "sl", "tp")}
        send(request, self.args.live, self.log, **details)

    def trail(self, tick):
        """Move the stops of our positions with the EA's trailing distance, every --trail-every seconds."""
        if self.latest is None or not self.latest["ok"]:
            return
        if time.time() - self.last_trail < self.args.trail_every:
            return
        if tick.time - self.latest["bar_ts"] > 2 * self.period:
            return                      # the EA has stopped writing rows
        self.last_trail = time.time()
        for move in trail_moves(self.ours(), self.latest, tick, self.info):
            details = {"ticket": move["ticket"], "side": move["side"], "price": move["price"],
                       "sl": move["sl"], "tp": move["tp"]}
            send(stop_request(self.args.symbol, move), self.args.live, self.log, **details)


def run(args):
    symbol = args.symbol
    path = Path(args.bridge_file) if args.bridge_file else COMMON_FILES / f"QGST_Bridge_{symbol}.csv"
    info = mt5.symbol_info(symbol)
    if info is None:
        print(f"The terminal has no symbol {symbol}. Check the name in Market Watch.")
        return 1
    if not info.visible:
        mt5.symbol_select(symbol, True)
    account = mt5.account_info()
    terminal = mt5.terminal_info()
    if account is None:
        print("The terminal is not logged in to an account.")
        return 1
    demo = account.trade_mode == mt5.ACCOUNT_TRADE_MODE_DEMO
    if args.live and not demo and not args.allow_real:
        print("Refused: this is not a demo account. Add --allow-real only if you mean it.")
        return 1
    if args.live and not terminal.trade_allowed:
        print("Refused: AutoTrading is off in the terminal. Switch it on, then run again.")
        return 1
    if args.live:
        mode = "LIVE on a demo account" if demo else "LIVE on a REAL account"
    else:
        mode = "DRY RUN, nothing is sent"
    print(f"Bridge for {symbol}: {mode}. Reading {path}", flush=True)

    log = ActionLog(Path(args.log))
    bridge = Bridge(args, info, log)
    lines, position = read_new_lines(path, 0)
    backlog = []
    for line in lines:
        if args.read_existing:
            backlog.append(line)
        else:
            bridge.note(line)
    started = time.time()
    try:
        while args.seconds <= 0 or time.time() - started < args.seconds:
            tick = mt5.symbol_info_tick(symbol)
            if tick is None:
                time.sleep(args.interval)
                continue
            new_lines, position = read_new_lines(path, position)
            for line in backlog + new_lines:
                bridge.feed(line, tick)
            backlog = []
            bridge.trail(tick)
            time.sleep(args.interval)
    finally:
        log.close()
    print(f"Stopped. Log: {args.log}", flush=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Trade on the signal of the bridge EA. Dry run unless --live.")
    parser.add_argument("--symbol", required=True, help="the broker's symbol, e.g. XAUUSDm")
    parser.add_argument("--lots", type=float, default=0.01, help="order size in lots (default 0.01)")
    parser.add_argument("--max-open", type=int, default=1, help="most open positions of ours (default 1)")
    parser.add_argument("--magic", type=int, default=20261130, help="magic number of our orders")
    parser.add_argument("--deviation", type=int, default=20, help="slippage allowed, in points")
    parser.add_argument("--max-age", type=float, default=90,
                        help="act only on rows written at most this many seconds after the bar opened")
    parser.add_argument("--trail-every", type=float, default=30,
                        help="seconds between stop updates (the EA uses 30)")
    parser.add_argument("--timeframe-minutes", type=int, default=15,
                        help="the EA's timeframe in minutes, used to check its rows are current")
    parser.add_argument("--interval", type=float, default=0.5, help="seconds between reads of the file")
    parser.add_argument("--seconds", type=float, default=0, help="stop after this many seconds (default: until Ctrl+C)")
    parser.add_argument("--live", action="store_true", help="send orders (default: check only)")
    parser.add_argument("--allow-real", action="store_true", help="allow --live on a real account")
    parser.add_argument("--read-existing", action="store_true",
                        help="also act on rows already in the file (for testing; off so old bars never trade)")
    parser.add_argument("--bridge-file", default="", help="the bridge CSV (default: the terminal's Common/Files)")
    parser.add_argument("--log", default=str(DEFAULT_LOG), help="CSV log of the actions")
    args = parser.parse_args(argv)
    if args.lots <= 0 or args.max_open < 1:
        parser.error("--lots must be above 0 and --max-open at least 1")

    if not mt5.initialize():
        print("Could not reach the MetaTrader 5 terminal:", mt5.last_error())
        print("Start the terminal and log in first.")
        return 1
    try:
        return run(args)
    except KeyboardInterrupt:
        print("Stopped by you.")
        return 0
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    sys.exit(main())
