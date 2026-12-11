"""The layout-4 hub: the order hub (hub.py) reading the EA's shared block, and keeping the record.

Run: python hub4.py config4.json   (config "layout": 4). Start-Bridge-Hub4.bat starts it.

It keeps the order logic of hub.Hub. What changes:
- the page's market, trades and candles come from the shared block (no CSV reads in the live path);
- a record thread drains the EA's outcomes as they are posted, writes records\\orders.csv, and writes every
  interaction to records\\interactions.csv;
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
        self.placed_revision = 0  # goes up when the page's placed list may have changed (the stream watches it)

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

    def record_loop(self):
        """Runs record_once every 2 ms, so an outcome is recorded within milliseconds of the EA posting it."""
        while True:
            try:
                self.record_once()
            except Exception as exc:       # keep recording; say what failed
                self.log("hub", "record error", {}, "error", repr(exc))
            time.sleep(0.002)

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
        return code, payload

    def close_order(self, body):
        code, payload = super().close_order(body)
        ticket = body.get("ticket") if isinstance(body, dict) else None
        if code == 200:
            self.log("page", "close", {"ticket": ticket}, "queued", f"close {ticket}")
        else:
            self.log("page", "close", {"ticket": ticket}, "refused", str(payload.get("error") or payload.get("errors")))
        return code, payload

    def close_all(self):
        code, payload = super().close_all()
        if code == 200:
            self.log("page", "close_all", {"tickets": payload.get("tickets", [])}, "started",
                     f"{payload.get('total')} orders")
        else:
            self.log("page", "close_all", {}, "refused", str(payload.get("error", "")))
        return code, payload


def make_handler():
    base = H.make_handler()

    class Handler(base):
        def _stream(self):
            """Server-sent events: the market and the open orders whenever the EA writes them (about every tick), the
            closed trades and placed list when they change, and the last result when it changes. Nothing is polled
            on the page side while this is open."""
            if not self._local_host():
                return self._json(403, {"error": "local requests only"})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            hub = self.server.hub
            sent_state, sent_full, sent_conf = None, None, None
            quiet_since = time.monotonic()
            try:
                while True:
                    state = hub.bridge.seq_snapshot()["state"]
                    conf = hub.confirmation()
                    full_key = (hub.bridge.seq_snapshot()["closed"], hub.placed_revision)
                    conf_key = (conf.get("signal_id"), conf.get("status"), conf.get("time_utc"))
                    if state != sent_state or full_key != sent_full or conf_key != sent_conf:
                        payload = {"type": "live", "market": hub.market_snapshot(), "open": hub.open_snapshot()}
                        if full_key != sent_full:
                            payload["full"] = hub.full_snapshot()
                            sent_full = full_key
                        if conf_key != sent_conf:
                            payload["confirmation"] = conf
                            sent_conf = conf_key
                        sent_state = state
                        self.wfile.write(b"data: " + json.dumps(payload).encode("utf-8") + b"\n\n")
                        self.wfile.flush()
                        quiet_since = time.monotonic()
                    elif time.monotonic() - quiet_since > 10:
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        quiet_since = time.monotonic()
                    time.sleep(0.001)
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
                body = json.loads(self.rfile.read(min(length, H.MAX_BODY)).decode("utf-8"))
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
    threading.Thread(target=hub.record_loop, daemon=True).start()
    hub.log("hub", "start", {"port": config["port"], "mapping": config["mapping_name"]}, "ok", "")
    server = ThreadingHTTPServer((config["host"], config["port"]), make_handler())
    server.hub = hub
    print(f"order hub (layout 4) on http://{config['host']}:{config['port']}  mapping={config['mapping_name']}",
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
