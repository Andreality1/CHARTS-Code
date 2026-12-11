"""The record of what was done, kept in two CSV files that only the hub writes:

- records\\orders.csv: one row for every outcome the EA posts (placed, refused, broker error, mismatch, closed),
  with what was asked, what happened, and the timing stamps in microseconds.
- records\\interactions.csv: one row for every interaction: the order page's requests (parameters, orders, closes),
  the chart's actions (sent to the hub), the EA's answers and its connection changes, and the hub's start.

Both programs read these same files for their history panels. Each row is written and flushed at once, so a crash
loses nothing that was already answered.
"""
import csv
import json
import os
import threading
from datetime import datetime, timezone

ORDER_COLUMNS = ["utc", "signal_id", "kind", "status", "ticket", "side", "volume", "requested_volume",
                 "requested_stop", "requested_take", "price", "stop_loss", "take_profit", "code", "reason",
                 "written_us", "read_us", "sent_us", "confirmed_us", "send_to_confirm_us", "hub_to_confirm_us"]
INTERACTION_COLUMNS = ["utc", "source", "action", "detail", "result", "message"]
KIND_NAMES = {1: "open", 2: "close"}


def utc_text(epoch_seconds=None):
    """UTC time as text, to the millisecond (now when no time is given)."""
    moment = datetime.now(timezone.utc) if epoch_seconds is None else datetime.fromtimestamp(epoch_seconds, timezone.utc)
    return moment.isoformat(timespec="milliseconds")


def _number(value):
    return "" if value in (None, 0, 0.0) else value


class CsvLog:
    """An append-only CSV file with a fixed header. Safe to write from several threads."""

    def __init__(self, path, columns):
        self.path = path
        self.columns = columns
        self.lock = threading.Lock()
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        fresh = not os.path.exists(path) or os.path.getsize(path) == 0
        self.file = open(path, "a", newline="", encoding="utf-8")
        self.writer = csv.writer(self.file)
        if fresh:
            self.writer.writerow(columns)
            self.file.flush()

    def write(self, row):
        with self.lock:
            self.writer.writerow([row.get(column, "") for column in self.columns])
            self.file.flush()

    def close(self):
        with self.lock:
            self.file.close()


def order_row(res, reason):
    """The orders.csv row for one outcome (res is the bridge's result dict)."""
    written, sent, confirmed = res.get("written_us") or 0, res.get("sent_us") or 0, res.get("confirmed_us") or 0
    return {
        "utc": utc_text(res.get("when") or None), "signal_id": res.get("id", ""),
        "kind": KIND_NAMES.get(res.get("kind"), ""), "status": res.get("status", ""),
        "ticket": _number(res.get("ticket")), "side": res.get("side") or "",
        "volume": _number(res.get("volume")), "requested_volume": _number(res.get("requested_volume")),
        "requested_stop": _number(res.get("requested_stop")), "requested_take": _number(res.get("requested_take")),
        "price": _number(res.get("price")), "stop_loss": _number(res.get("sl")),
        "take_profit": _number(res.get("tp")), "code": _number(res.get("code")), "reason": reason,
        "written_us": _number(written), "read_us": _number(res.get("read_us")), "sent_us": _number(sent),
        "confirmed_us": _number(confirmed),
        "send_to_confirm_us": round(confirmed - sent, 1) if sent and confirmed else "",
        "hub_to_confirm_us": round(confirmed - written, 1) if written and confirmed else "",
    }


def read_tail(path, limit):
    """The last limit rows of a record file, oldest first, as dicts. A missing file gives no rows."""
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return rows[-limit:]


def interaction_detail(detail):
    return json.dumps(detail or {}, sort_keys=True)
