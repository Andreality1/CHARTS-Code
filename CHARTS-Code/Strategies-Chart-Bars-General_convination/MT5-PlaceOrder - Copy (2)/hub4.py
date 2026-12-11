"""The layout-4 hub: the order hub (hub.py) reading the EA's shared block, and keeping the record.

Run: python hub4.py config4.json   (config "layout": 4). Start-Bridge-Hub4.bat starts it.

It keeps the order logic of hub.Hub. What changes:
- the page's market, trades and candles come from the shared block (no CSV reads in the live path);
- a state thread sleeps until the EA rings the block's event (an order taken, a publish, an outcome), then records the
  outcomes into records\\orders.csv, writes the interactions to records\\interactions.csv, and wakes the page streams.
  Nothing in the hub polls: the threads wait for the EA;
- /api/stream pushes the market, the open orders, the closed trades, the last result and the buttons' state;
- /api/records and /api/interactions give the two record files to the pages; /api/log takes the chart's actions.
"""
import json
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer

import hub as H
from bridge4 import Bridge4
from records import (INTERACTION_COLUMNS, ORDER_COLUMNS, CsvLog, interaction_detail, order_row, read_tail)


def result_reason(res):
    """The reason text the page shows for an outcome (empty when there is none)."""
    code, status = res.get("code"), res.get("status_code")
    if status == 2:
        return H.REFUSAL_REASONS.get(code, f"refusal code {code}")
    if status == 3:
        return H.BROKER_ERRORS.get(code, f"the broker refused the order (MT5 error {code})")
    if status == 4:
        return "placed, but the stop, take or volume differs from what was sent: check the trade in MT5"
    return ""


class Hub4(H.Hub):
    def __init__(self, config):
        super().__init__(config)
        self.v4 = isinstance(self.bridge, Bridge4)
        if not self.v4:
            raise ValueError('Hub4 needs config "layout": 4')
        folder = config.get("records_dir") or os.path.join(H.HERE, "records")
        self.orders_log = CsvLog(os.path.join(folder, "orders.csv"), ORDER_COLUMNS)
        self.interactions_log = CsvLog(os.path.join(folder, "interactions.csv"), INTERACTION_COLUMNS)
        self.records_lock = threading.Lock()
        self.placed = {}          # ticket -> the page's row for an order sent from this page
        self._connected_before = None
        self.placed_revision = 0  # goes up when the page's placed list may have changed
        self.changed = threading.Condition()   # rung on every change the streams must see
        self.generation = 0                    # counts those changes; a waiter compares it to what it saw

    # ---- waiting and telling the streams ------------------------------------------------------------------------
    def notify(self):
        with self.changed:
            self.generation += 1
            self.changed.notify_all()

    def current_generation(self):
        with self.changed:
            return self.generation

    def wait_change(self, seen, deadline):
        """Waits until the generation is no longer `seen`, or the deadline. Returns at once if it already moved."""
        with self.changed:
            self.changed.wait_for(lambda: self.generation != seen,
                                  timeout=max(0.0, min(0.1, deadline - time.monotonic())))

    # ---- the record ----------------------------------------------------------------------------------------------
    def log(self, source, action, detail=None, result="", message=""):
        """Writes one interaction. Never raises: a failed log line must not stop an order."""
        try:
            self.interactions_log.write({"utc": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z",
                                         "source": source, "action": action,
                                         "detail": interaction_detail(detail), "result": result,
                                         "message": message})
        except OSError as exc:
            print(f"interaction log failed: {exc!r}", flush=True)

    def record_outcome(self, res):
        reason = result_reason(res)
        try:
            self.orders_log.write(order_row(res, reason))
        except OSError as exc:
            print(f"orders log failed: {exc!r}", flush=True)
        self.log("ea", "outcome", {"signal_id": res["id"], "ticket": res["ticket"] or None, "side": res.get("side"),
                                   "kind": res.get("kind")}, res["status"], reason)
        ticket = res["ticket"]
        with self.records_lock:
            self.placed_revision += 1
            if res["status_code"] == H.PLACED_STATUS and ticket and res.get("side"):
                when = int(res["when"])
                self.placed[ticket] = {"ticket": ticket, "side": res["side"], "lots": res["volume"],
                                       "placed_at": when, "placed_time": H.local_time_text(when),
                                       "open_price": res["price"], "stop_loss": res["sl"] or None,
                                       "take_profit": res["tp"] or None, "result": "placed",
                                       "close_price": None, "close_time": None}
            elif res["status_code"] == H.CLOSED_STATUS and ticket in self.placed:
                item = self.placed[ticket]
                item["result"] = "closed here"
                item["close_price"] = res["price"] or None
                item["close_time"] = H.local_time_text(int(res["when"]))

    def record_once(self):
        """Takes the EA's posted outcomes into the record, and logs a change in the EA's connection."""
        self.bridge.drain_results()
        for res in self.bridge.take_records():
            self.record_outcome(res)
        connected = self.status()["bridge"]["connected"]
        if connected != self._connected_before:
            self.log("ea", "connection", {}, "connected" if connected else "not seen", "")
            self._connected_before = connected

    def state_loop(self):
        """Sleeps in the kernel until the EA rings the block's event, then records what changed and tells the streams.
        It wakes on each EA publish, each order taken and each outcome; the 100 ms timeout only refreshes the
        connection check."""
        while True:
            try:
                self.bridge.wait_state(100)
                self.record_once()
                self.notify()
            except Exception as exc:       # keep going; say what failed
                self.log("hub", "record error", {}, "error", repr(exc))
                time.sleep(0.01)

    def close(self):
        self.orders_log.close()
        self.interactions_log.close()

    # ---- the page's live view, from the block ---------------------------------------------------------------------
    def market_snapshot(self):
        return self.bridge.market_snapshot(self.market_max_age)

    def open_snapshot(self):
        """The open orders with the price now and the profit: what changes on each tick."""
        return self.bridge.open_view(self.trades_max_age)

    def full_snapshot(self):
        """The closed trades and the orders sent from this page: what changes only when a trade closes or a result
        comes back. The stream sends it when that changes."""
        open_view = self.bridge.open_view(self.trades_max_age)
        closed = self.bridge.closed_view()
        with self.records_lock:
            placed = sorted((dict(item) for item in self.placed.values()), key=lambda item: item["placed_at"],
                            reverse=True)
        if open_view["fresh"]:
            H.give_placed_states(placed, open_view["open"], closed)
        return {"fresh": open_view["fresh"], "closed": closed, "placed": placed}

    def trades_snapshot(self):
        open_view = self.open_snapshot()
        full = self.full_snapshot()
        return {"fresh": open_view["fresh"], "age_seconds": open_view["age_seconds"], "open": open_view["open"],
                "closed": full["closed"], "placed": full["placed"], "time_zone": "MT5 server time"}

    def bars_snapshot(self):
        return self.bridge.bars_snapshot(self.bars_max_age)

    # ---- the page's actions, recorded -----------------------------------------------------------------------------
    def update(self, changes):
        version, values = super().update(changes)
        if version is None:
            self.log("page", "parameters", changes, "refused", json.dumps(values, sort_keys=True))
        else:
            self.log("page", "parameters", changes, "accepted", f"parameters v{version}")
        return version, values

    def send_signal(self, body):
        code, payload = super().send_signal(body)
        detail = body if isinstance(body, dict) else {}
        if code == 200:
            self.log("page", "order", detail, "queued", f"order {payload['signal_id']}")
        else:
            self.log("page", "order", detail, "refused", str(payload.get("error") or payload.get("errors")))
        self.notify()
        return code, payload

    def close_order(self, body):
        code, payload = super().close_order(body)
        ticket = body.get("ticket") if isinstance(body, dict) else None
        if code == 200:
            self.log("page", "close", {"ticket": ticket}, "queued", f"close {ticket}")
        else:
            self.log("page", "close", {"ticket": ticket}, "refused", str(payload.get("error") or payload.get("errors")))
        self.notify()
        return code, payload

    def close_all(self):
        code, payload = super().close_all()
        if code == 200:
            self.log("page", "close_all", {"tickets": payload.get("tickets", [])}, "started",
                     f"{payload.get('total')} orders")
        else:
            self.log("page", "close_all", {}, "refused", str(payload.get("error", "")))
        self.notify()
        return code, payload

    # ---- Close all: each close waits for the EA's answer, woken by the answer itself (no fixed sleeps) -----------
    def _close_and_wait(self, ticket):
        deadline = time.monotonic() + H.CLOSE_ALL_WAIT
        while self.bridge.status()["signal_pending"]:      # the EA has not taken the previous signal yet
            seen = self.current_generation()
            if time.monotonic() > deadline:
                return {"ticket": ticket, "status": "no answer", "reason": "the EA did not take the previous signal"}
            self.wait_change(seen, deadline)
        with self.lock:
            code, payload = self._send_close(ticket)
        self.notify()
        if code != 200:
            return {"ticket": ticket, "status": "not sent", "reason": payload.get("error", "refused")}
        signal_id = payload["signal_id"]
        while time.monotonic() < deadline:
            seen = self.current_generation()
            answer = self.confirmation()
            if answer.get("signal_id") == signal_id:
                return {"ticket": ticket, "status": answer["status"],
                        "reason": answer.get("reason", answer["status"])}
            self.wait_change(seen, deadline)
        return {"ticket": ticket, "status": "no answer", "reason": "the EA did not answer in time"}

    def _close_each(self, tickets):
        stopped = False
        for ticket in tickets:
            if stopped:
                outcome = {"ticket": ticket, "status": "not tried", "reason": "stopped after an earlier close"}
            else:
                try:
                    outcome = self._close_and_wait(ticket)
                except H.BridgeError as exc:
                    outcome = {"ticket": ticket, "status": "no answer", "reason": str(exc)}
                stopped = outcome["status"] in ("no answer", "not sent")
            with self.lock:
                self.closing["results"].append(outcome)
                if outcome["status"] != "not tried":
                    self.closing["done"] += 1
            self.notify()
        with self.lock:
            self.closing["running"] = False
        self.notify()


def make_handler():
    base = H.make_handler()

    class Handler(base):
        # One connection serves many requests (the page's fetches reuse it). A response is a few small writes: send
        # each at once, not after the previous one is acknowledged.
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True
        timeout = 60                    # an idle connection is closed after a minute

        def _stream(self):
            """Server-sent events. A message goes out when the hub's state changed: the market and the open orders
            (on each EA publish, about every tick), the closed trades and placed list (when they change), the last
            result, and the buttons' state (an order taken, a close-all's progress). Nothing is polled on the page."""
            if not self._local_host():
                return self._json(403, {"error": "local requests only"})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.close_connection = True        # the stream has no length: it ends when the connection closes
            self.send_header("Connection", "close")
            self.end_headers()
            hub = self.server.hub
            sent = None
            quiet_since = time.monotonic()
            try:
                seen = None                         # the generation the last snapshot was started from
                while True:
                    if seen is not None:
                        hub.wait_change(seen, time.monotonic() + 10)
                        if hub.current_generation() == seen:
                            if time.monotonic() - quiet_since > 10:
                                self.wfile.write(b": keep-alive\n\n")
                                self.wfile.flush()
                                quiet_since = time.monotonic()
                            continue
                    # Read before the snapshot: a change made while the snapshot is built is seen by the next wait.
                    seen = hub.current_generation()
                    snap = hub.bridge.seq_snapshot()
                    conf = hub.confirmation()
                    closing = hub.closing_snapshot()
                    pending = hub.bridge.status()["signal_pending"]
                    keys = {"state": snap["state"], "full": (snap["closed"], hub.placed_revision),
                            "conf": (conf.get("signal_id"), conf.get("status"), conf.get("time_utc")),
                            "buttons": (pending, closing["running"], closing["done"], closing["total"])}
                    if keys == sent:
                        continue
                    payload = {"type": "live", "market": hub.market_snapshot(), "open": hub.open_snapshot(),
                               "state": {"pending": pending, "closing": closing}}
                    if sent is None or keys["full"] != sent["full"]:
                        payload["full"] = hub.full_snapshot()
                    if sent is None or keys["conf"] != sent["conf"]:
                        payload["confirmation"] = conf
                    sent = keys
                    self.wfile.write(b"data: " + json.dumps(payload).encode("utf-8") + b"\n\n")
                    self.wfile.flush()
                    quiet_since = time.monotonic()
            except OSError:
                return                      # the page closed the stream

        def do_GET(self):
            if self.path.startswith("/api/stream"):
                return self._stream()
            if self.path.startswith("/api/records") or self.path.startswith("/api/interactions"):
                if not self._local_host():
                    return self._json(403, {"error": "local requests only"})
                hub = self.server.hub
                if self.path.startswith("/api/records"):
                    return self._json(200, {"rows": read_tail(hub.orders_log.path, 200)})
                return self._json(200, {"rows": read_tail(hub.interactions_log.path, 200)})
            return super().do_GET()

        def do_POST(self):
            if self.path != "/api/log":
                return super().do_POST()
            port = self.server.server_address[1]
            if not self._local_host():
                return self._json(403, {"error": "local requests only"})
            origin = self.headers.get("Origin")
            if origin is not None and not H.local_origin(origin, port):
                return self._json(403, {"error": "cross-site requests are refused"})
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._json(415, {"error": "send JSON (Content-Type: application/json)"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._json(400, {"error": "bad Content-Length"})
            if length <= 0 or length > H.MAX_BODY:
                return self._json(400, {"error": "body must be 1 to %d bytes" % H.MAX_BODY})
            raw = self.rfile.read(length)
            self.body_read = True
            try:
                body = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._json(400, {"error": "body is not valid JSON"})
            if not isinstance(body, dict) or not isinstance(body.get("action"), str):
                return self._json(400, {"error": 'body must be {"action": "...", "detail": {...}}'})
            self.server.hub.log(str(body.get("source", "chart"))[:20], body["action"][:40],
                                body.get("detail") if isinstance(body.get("detail"), dict) else {},
                                str(body.get("result", ""))[:40], str(body.get("message", ""))[:200])
            return self._json(200, {"logged": True})

    return Handler


def main():
    cfg_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(H.HERE, "config4.json")
    with open(cfg_path, encoding="utf-8") as f:
        config = json.load(f)
    hub = Hub4(config)
    threading.Thread(target=hub.watch_forever, daemon=True).start()
    threading.Thread(target=hub.state_loop, daemon=True).start()
    hub.log("hub", "start", {"port": config["port"], "mapping": config["mapping_name"]}, "ok", "")
    server = ThreadingHTTPServer((config["host"], config["port"]), make_handler())
    server.hub = hub
    print(f"order hub (layout 4) on http://{config['host']}:{config['port']}  mapping={config['mapping_name']}",
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
