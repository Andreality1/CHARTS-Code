"""Watch the MetaTrader 5 terminal and log every trade it opens, moves and closes.

Read-only: this script never sends an order. It only reads the positions,
pending orders and deals of the terminal that is already running.

Run it from the project folder, with the terminal open and logged in to a demo
account:

    python -B live-lab/watch_ea.py --comment-contains QGST

Every --interval seconds it looks at the open positions and pending orders and
compares them with the previous look. Each change is one row in the CSV log
(default: ea-log/ea-trades.csv in the project folder):

    opened         a position appeared (the EA opened a trade)
    modified       a position's stop, target or volume changed
    partial_close  an exit deal of a position that is still open
    closed         the last exit deal of a position (price and profit)
    order_new      a pending order appeared
    order_gone     a pending order left the list (filled or cancelled)

Times: MT5 reports its own server clock, kept in server_time. utc_est takes off
the broker's offset from UTC, measured from the latest tick and rounded to the
half hour. Check it while the market is open.
"""

import argparse
import csv
import datetime as dt
import sys
import time
from pathlib import Path

try:
    import MetaTrader5 as mt5
except ImportError:
    sys.exit("The MetaTrader5 package is not installed for this Python.")

PROJECT = Path(__file__).resolve().parent.parent
DEFAULT_LOG = PROJECT / "ea-log" / "ea-trades.csv"
COLUMNS = ["seen_utc", "event", "note", "ticket", "deal", "symbol", "side", "volume",
           "price", "sl", "tp", "profit", "magic", "comment", "server_time", "utc_est"]
EXIT_ENTRIES = (mt5.DEAL_ENTRY_OUT, mt5.DEAL_ENTRY_OUT_BY)
ORDER_SIDES = {0: "buy", 1: "sell", 2: "buy limit", 3: "sell limit", 4: "buy stop", 5: "sell stop"}
WAIT_LOOKS = 10  # looks to wait for an exit deal to reach the history


def stamp(ts=None):
    """A Unix time as 'YYYY-MM-DD HH:MM:SS' in UTC."""
    ts = time.time() if ts is None else ts
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def broker_offset_hours(symbol):
    """Broker clock minus UTC, in hours to the half hour. None if there is no tick."""
    tick = mt5.symbol_info_tick(symbol) if symbol else None
    if tick is None:
        return None
    return round((tick.time - time.time()) / 1800) / 2


def pick_symbol(wanted):
    """A symbol with a live tick, used to measure the broker clock."""
    if wanted:
        return wanted
    for info in mt5.symbols_get() or ():
        if info.visible and mt5.symbol_info_tick(info.name) is not None:
            return info.name
    return None


def position_row(p):
    return {"ticket": p.ticket, "symbol": p.symbol,
            "side": "buy" if p.type == mt5.POSITION_TYPE_BUY else "sell",
            "volume": p.volume, "price": p.price_open, "sl": p.sl, "tp": p.tp,
            "magic": p.magic, "comment": p.comment,
            "time": p.time, "time_update": p.time_update}


def order_row(o):
    return {"ticket": o.ticket, "symbol": o.symbol, "side": ORDER_SIDES.get(o.type, str(o.type)),
            "volume": o.volume_initial, "price": o.price_open, "sl": o.sl, "tp": o.tp,
            "magic": o.magic, "comment": o.comment, "time": o.time_setup}


def wanted(args, magic, comment):
    if args.magic is not None and magic != args.magic:
        return False
    return args.comment_contains in (comment or "")


class Recorder:
    """Writes one CSV row per event, flushes it, and prints a line for it."""

    def __init__(self, handle, writer, offset):
        self.handle = handle
        self.writer = writer
        self.offset = offset  # broker offset in hours, or None
        self.count = 0

    def write(self, event, row, note="", server_ts=None, **changes):
        values = {**row, **changes}
        self.writer.writerow({
            "seen_utc": stamp(),
            "event": event,
            "note": note,
            "ticket": values["ticket"],
            "deal": values.get("deal", ""),
            "symbol": values["symbol"],
            "side": values["side"],
            "volume": values.get("volume", ""),
            "price": values.get("price", ""),
            "sl": values.get("sl", ""),
            "tp": values.get("tp", ""),
            "profit": values.get("profit", ""),
            "magic": values.get("magic", ""),
            "comment": values.get("comment", ""),
            "server_time": stamp(server_ts) if server_ts else "",
            "utc_est": (stamp(server_ts - self.offset * 3600)
                        if server_ts and self.offset is not None else ""),
        })
        self.handle.flush()
        self.count += 1
        line = (f"{stamp()}  {event:<13} ticket {values['ticket']}  {values['side']} "
                f"{values.get('volume', '')} @ {values.get('price', '')}  "
                f"sl {values.get('sl', '')}  tp {values.get('tp', '')}")
        if "profit" in changes:
            line += f"  profit {changes['profit']}"
        if note:
            line += f"  ({note})"
        print(line, flush=True)


def log_exit_deals(rec, row, event, logged):
    """Write the exit deals of this position that are not written yet. Returns how many."""
    written = 0
    for deal in mt5.history_deals_get(position=row["ticket"]) or ():
        if deal.entry in EXIT_ENTRIES and deal.ticket not in logged:
            logged.add(deal.ticket)
            rec.write(event, row, server_ts=deal.time, deal=deal.ticket,
                      volume=deal.volume, price=deal.price, profit=deal.profit)
            written += 1
    return written


def watch(args):
    log_path = Path(args.log)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not log_path.exists() or log_path.stat().st_size == 0
    symbol = pick_symbol(args.symbol)
    offset = broker_offset_hours(symbol)
    print(f"Watching the MT5 terminal every {args.interval} s. Log: {log_path}", flush=True)
    if offset is None:
        print("No live symbol to measure the broker clock, so utc_est stays blank.", flush=True)
    else:
        print(f"Broker clock is {offset:+.1f} h from UTC (measured on {symbol}).", flush=True)

    previous_pos, previous_orders = {}, {}
    closing = {}    # position ticket -> [last row, looks left]
    logged = set()  # exit deal tickets already written
    first_look = True
    errors = 0
    started = time.time()
    with open(log_path, "a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        if new_file:
            writer.writeheader()
        rec = Recorder(handle, writer, offset)
        while args.seconds <= 0 or time.time() - started < args.seconds:
            positions = mt5.positions_get()
            orders = mt5.orders_get()
            if positions is None or orders is None:
                errors += 1
                if errors == 1:
                    print("The terminal did not answer:", mt5.last_error(), flush=True)
                time.sleep(args.interval)
                continue
            if errors:
                print("The terminal answers again.", flush=True)
                errors = 0
            measured = broker_offset_hours(symbol)
            if measured is not None:
                rec.offset = measured

            current_pos = {p.ticket: position_row(p) for p in positions
                           if wanted(args, p.magic, p.comment)}
            current_orders = {o.ticket: order_row(o) for o in orders
                              if wanted(args, o.magic, o.comment)}
            note = "already open when watching started" if first_look else ""

            for ticket, row in current_pos.items():
                old = previous_pos.get(ticket)
                if old is None:
                    rec.write("opened", row, note, server_ts=row["time"])
                elif (old["sl"], old["tp"], old["volume"]) != (row["sl"], row["tp"], row["volume"]):
                    rec.write("modified", row, server_ts=row["time_update"])
                    if row["volume"] < old["volume"]:
                        log_exit_deals(rec, row, "partial_close", logged)
            for ticket, row in previous_pos.items():
                if ticket not in current_pos:
                    closing[ticket] = [row, WAIT_LOOKS]
            for ticket in list(closing):
                row, looks_left = closing[ticket]
                if log_exit_deals(rec, row, "closed", logged):
                    del closing[ticket]
                elif looks_left <= 1:
                    rec.write("closed", row, "exit deal not found in history")
                    del closing[ticket]
                else:
                    closing[ticket][1] = looks_left - 1

            for ticket, row in current_orders.items():
                if ticket not in previous_orders:
                    rec.write("order_new", row, note, server_ts=row["time"])
            for ticket, row in previous_orders.items():
                if ticket not in current_orders:
                    rec.write("order_gone", row)

            previous_pos, previous_orders = current_pos, current_orders
            first_look = False
            time.sleep(args.interval)
    print(f"Stopped. {rec.count} row(s) written to {log_path}", flush=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Log the trades the MT5 terminal opens, moves and closes. Read-only.")
    parser.add_argument("--magic", type=int, help="only trades with this magic number")
    parser.add_argument("--comment-contains", default="",
                        help="only trades whose comment contains this text, e.g. QGST")
    parser.add_argument("--symbol", default="",
                        help="symbol used to measure the broker clock (default: any live symbol)")
    parser.add_argument("--interval", type=float, default=0.5,
                        help="seconds between looks (default 0.5)")
    parser.add_argument("--seconds", type=float, default=0,
                        help="stop after this many seconds (default: until Ctrl+C)")
    parser.add_argument("--log", default=str(DEFAULT_LOG), help="CSV file to append to")
    args = parser.parse_args(argv)
    args.interval = max(0.1, args.interval)

    if not mt5.initialize():
        print("Could not reach the MetaTrader 5 terminal:", mt5.last_error())
        print("Start the terminal, log in to a demo account, then run this again.")
        return 1
    try:
        return watch(args)
    except KeyboardInterrupt:
        print("Stopped by you.", flush=True)
        return 0
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    sys.exit(main())
