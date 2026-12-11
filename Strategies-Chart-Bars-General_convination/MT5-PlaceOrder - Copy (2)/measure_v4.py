"""Measures the layout-4 path on this PC, end to end, with the real programs:

- hub4.py (the order hub, layout 4), started on a test port and a test block name;
- app.py (the chart server), reading the same block, with a fake MetaTrader5 module (made-up ticks);
- the layout-4 DLL (test build) and a stand-in EA in this process. The stand-in fills every order at once, so the
  broker's own answer time is NOT in these numbers: they show what this program adds, step by step.

Run: python measure_v4.py   (after build_v4.bat). Nothing live is touched: test port, test block, temp folders.
"""
import http.client
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from ctypes import byref, c_double, c_int, c_longlong

import bridge4  # noqa: F401  (imported so a missing module fails here, not in a child process)
import layout_v4 as L
from bridge import now_us
from test_bridge4 import TEST_NAME, doubles, load_dll

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), "Strategies-Test-Bar-GPU-ChartDisplay")
HUB_PORT = 8797
CHART_PORT = 8798
ORDERS = 25

FAKE_MT5 = '''
import math, time
from types import SimpleNamespace
COPY_TICKS_ALL = 0
def price_at(ms):
    t = ms / 1000.0
    return round(4100 + 6 * math.sin(t / 3000.0) + 2 * math.sin(t / 451.0), 3)
class Column(list):
    def tolist(self):
        return list(self)
class Ticks(dict):
    def __len__(self):
        return len(self["time_msc"])
def ticks(start_ms, stop_ms, step_ms):
    times, bids, asks = Column(), Column(), Column()
    for ms in range(start_ms, stop_ms, step_ms):
        bid = price_at(ms)
        times.append(ms)
        bids.append(bid)
        asks.append(round(bid + 0.3, 3))
    out = Ticks()
    out["time_msc"], out["bid"], out["ask"] = times, bids, asks
    return out
def initialize(*args, **kwargs):
    return True
def last_error():
    return (1, "fake MT5")
def terminal_info():
    return SimpleNamespace(connected=True, ping_last=1200)
def symbol_select(symbol, enable):
    return True
def copy_ticks_range(symbol, date_from, date_to, flags):
    stop = min(int(date_to.timestamp() * 1000), int(time.time() * 1000))
    return ticks(int(date_from.timestamp() * 1000), stop, 5000)
def copy_ticks_from(symbol, date_from, count, flags):
    now = int(time.time() * 1000)
    return ticks(max(int(date_from.timestamp() * 1000), now - 2000), now + 1, 250)
'''


class StandInEA(threading.Thread):
    """Plays GoldOrderEA4 through the DLL: takes each order, fills it at once, posts the outcome, publishes."""

    def __init__(self, dll):
        super().__init__(daemon=True)
        self.dll = dll
        self.price = 4100.0
        self.positions = []
        self.closed = []
        self.events = {}
        self.stop_flag = threading.Event()

    def publish_market(self):
        now = self.dll.G4_NowUs()
        self.dll.G4_PublishMarket("XAUUSDm", "USD", doubles([
            self.price, self.price + 0.3, time.time() * 1000, time.time(), time.time(), 10800, 1, 5555, 1, 1,
            now, 0, 0, 0, 0, 0]))

    def publish_orders(self):
        self.dll.G4_OrdersBegin()
        for index, p in enumerate(self.positions):
            self.dll.G4_OrderRow(index, doubles([p["ticket"], p["side"], p["volume"], p["open_time"],
                                                 p["open_price"], p["sl"], p["tp"], 0.0]), p["comment"])
        self.dll.G4_OrdersEnd(len(self.positions))

    def publish_closed(self):
        self.dll.G4_ClosedBegin()
        for index, c in enumerate(self.closed):
            self.dll.G4_ClosedRow(index, doubles([c["ticket"], c["side"], c["volume"], c["open_time"],
                                                  c["open_price"], c["sl"], c["tp"], c["close_time"],
                                                  c["close_price"], 0.0]), c["comment"])
        self.dll.G4_ClosedEnd(len(self.closed))

    def take_one(self):
        i, k, s = c_int(), c_int(), c_int()
        v, st, tk, w = c_double(), c_double(), c_double(), c_double()
        t, cr = c_longlong(), c_longlong()
        if self.dll.G4_TakeOrder(byref(i), byref(k), byref(s), byref(v), byref(st), byref(tk), byref(t),
                                 byref(cr), byref(w)) != 1:
            return False
        read = self.dll.G4_NowUs()
        oid, kind, side, volume, stop, take, ticket, written = (i.value, k.value, s.value, v.value, st.value,
                                                                 tk.value, t.value, w.value)
        if kind == 1:
            sent = self.dll.G4_NowUs()
            confirmed = self.dll.G4_NowUs()
            sl = (self.price - stop if side == 1 else self.price + stop) if stop > 0 else 0.0
            tp = (self.price + take if side == 1 else self.price - take) if take > 0 else 0.0
            pos = {"ticket": 5000 + oid, "side": side, "volume": volume, "open_time": int(time.time()),
                   "open_price": self.price, "sl": sl, "tp": tp, "comment": f"sig{oid}"}
            self.positions.insert(0, pos)
            self.dll.G4_PostResult(oid, 1, 0, 1, pos["ticket"], volume, self.price, sl, tp, written, read, sent,
                                   confirmed)
            self.publish_orders()
        else:
            sent = self.dll.G4_NowUs()
            found = [p for p in self.positions if p["ticket"] == ticket]
            if found:
                self.positions.remove(found[0])
                self.closed.insert(0, {"ticket": ticket, "side": found[0]["side"], "volume": found[0]["volume"],
                                       "open_time": found[0]["open_time"], "open_price": found[0]["open_price"],
                                       "sl": 0.0, "tp": 0.0, "close_time": int(time.time()),
                                       "close_price": self.price, "comment": found[0]["comment"]})
                self.dll.G4_PostResult(oid, 5, 0, 2, ticket, volume, self.price, 0, 0, written, read, sent,
                                       self.dll.G4_NowUs())
                self.publish_orders()
                self.publish_closed()
            else:
                self.dll.G4_PostResult(oid, 2, 0, 14, ticket, 0, 0, 0, 0, written, read, sent, self.dll.G4_NowUs())
        self.events[oid] = {"read": read, "posted": self.dll.G4_NowUs()}
        return True

    def run(self):
        self.dll.G4_SetInfo(8, int(time.time()))
        self.publish_market()
        self.publish_orders()
        self.publish_closed()
        last_market = 0.0
        while not self.stop_flag.is_set():
            self.dll.G4_Heartbeat()
            while self.take_one():
                pass
            if time.time() - last_market > 0.25:
                self.publish_market()
                last_market = time.time()
            time.sleep(0.001)


def wait_until(check, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(0.0005)
    raise TimeoutError("timed out waiting")


def request(port, method, path, payload=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, None if payload is None else json.dumps(payload),
                 {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
    resp = conn.getresponse()
    data = json.loads(resp.read() or b"{}")
    conn.close()
    return resp.status, data


def watch_chart(sink):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{CHART_PORT}/stream", timeout=3600) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("data:"):
                    message = json.loads(line[5:].strip())
                    if message.get("type") == "orders":
                        sink.append((now_us(), message))
    except (OSError, ValueError):
        return                      # the chart was stopped at the end of the run


def stats(values):
    values = sorted(values)
    return statistics.median(values), values[-1]


def main():
    work = tempfile.mkdtemp(prefix="measure_v4_")
    fake = os.path.join(work, "fake_mt5")
    os.makedirs(fake)
    with open(os.path.join(fake, "MetaTrader5.py"), "w", encoding="utf-8") as f:
        f.write(FAKE_MT5)
    config = {"host": "127.0.0.1", "port": HUB_PORT, "mapping_name": TEST_NAME, "layout": 4,
              "params_file": os.path.join(work, "params.json"), "heartbeat_timeout_seconds": 10,
              "records_dir": os.path.join(work, "records")}
    cfg_path = os.path.join(work, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(config, f)

    dll = load_dll()
    assert dll.G4_Open() == 1
    ea = StandInEA(dll)
    ea.start()
    log = open(os.path.join(work, "run.log"), "w", encoding="utf-8")
    hub = subprocess.Popen([sys.executable, os.path.join(HERE, "hub4.py"), cfg_path], cwd=HERE,
                           stdout=log, stderr=subprocess.STDOUT)
    env = dict(os.environ, LIVE_LAB_PORT=str(CHART_PORT), ORDER_BLOCK_NAME=TEST_NAME, ORDER_BLOCK_PATH=HERE,
               ORDER_HUB_URL=f"http://127.0.0.1:{HUB_PORT}", PYTHONPATH=fake, PYTHONUTF8="1")
    chart = subprocess.Popen([sys.executable, os.path.join(CHART, "app.py")], cwd=CHART, env=env,
                             stdout=log, stderr=subprocess.STDOUT)
    sink = []
    try:
        wait_until(lambda: _answers(HUB_PORT, "/api/status"), 30)
        wait_until(lambda: _answers(CHART_PORT, "/api/styles"), 120)
        threading.Thread(target=watch_chart, args=(sink,), daemon=True).start()
        time.sleep(1.0)

        opened = []
        for n in range(ORDERS):
            t0 = now_us()
            status, body = request(HUB_PORT, "POST", "/api/signal", {
                "side": "buy" if n % 2 == 0 else "sell", "volume": 0.01, "stop_distance": 3.0, "take_distance": 5.0})
            if status != 200:
                raise RuntimeError(f"order refused: {body}")
            sid = body["signal_id"]
            ticket = 5000 + sid
            ea_event = wait_until(lambda: ea.events.get(sid))
            recv, msg = wait_until(lambda: _seen(sink, t0, lambda m: ticket in [r["ticket"] for r in m["open"]]))
            opened.append({"t0": t0, "ticket": ticket, "ea": ea_event, "recv": recv, "msg": msg})

        closed = []
        for item in opened:
            t0 = now_us()
            status, body = request(HUB_PORT, "POST", "/api/close", {"ticket": item["ticket"]})
            if status != 200:
                raise RuntimeError(f"close refused: {body}")
            ea_event = wait_until(lambda: ea.events.get(body.get("signal_id") or -1))
            recv, msg = wait_until(lambda: _seen(sink, t0, lambda m: item["ticket"] in [r["ticket"] for r in m["closed"]]))
            closed.append({"t0": t0, "ea": ea_event, "recv": recv, "msg": msg})
    finally:
        ea.stop_flag.set()
        for proc in (chart, hub):
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        log.close()

    _report(opened + closed, os.path.join(work, "records", "orders.csv"))
    dll.G4_Close()


def _answers(port, path):
    try:
        status, _ = request(port, "GET", path)
        return status == 200
    except OSError:
        return False


def _seen(sink, since, predicate):
    for recv, message in list(sink):
        if recv >= since and predicate(message):
            return recv, message
    return None


def _report(items, orders_csv):
    stamp_to_chart = [(i["msg"]["block"]["seen_us"] - max(i["msg"]["block"]["orders_updated_us"],
                                                         i["msg"]["block"]["closed_updated_us"])) for i in items]
    transport = [i["recv"] - i["msg"]["block"]["seen_us"] for i in items]
    click_to_chart = [i["recv"] - i["t0"] for i in items]
    rows = []
    if os.path.exists(orders_csv):
        with open(orders_csv, newline="", encoding="utf-8") as f:
            import csv
            rows = list(csv.DictReader(f))
    hub_to_ea = [float(r["read_us"]) - float(r["written_us"]) for r in rows if r["written_us"] and r["read_us"]]
    ea_prep = [float(r["sent_us"]) - float(r["read_us"]) for r in rows if r["sent_us"] and r["read_us"]]
    send_confirm = [float(r["confirmed_us"]) - float(r["sent_us"]) for r in rows if r["sent_us"] and r["confirmed_us"]]
    lines = [f"Measured on this PC: {ORDERS} orders and their {ORDERS} closes. The stand-in EA fills at once, so the "
             "broker's answer time is not included.", ""]

    def line(name, values, unit):
        if not values:
            lines.append(f"{name}: no data")
            return
        med, top = stats(values)
        lines.append(f"{name}: median {med:,.0f} {unit}, worst {top:,.0f} {unit}")

    line("hub writes the order -> EA takes it (hub to EA)", hub_to_ea, "us")
    line("EA takes it -> trade request sent (EA's own work)", ea_prep, "us")
    line("trade request sent -> confirmed (broker's part: 0 here)", send_confirm, "us")
    line("EA publishes the block -> chart message built", stamp_to_chart, "us")
    line("chart message built -> received by a page", transport, "us")
    line("click on the hub -> the chart has it", click_to_chart, "us")
    lines.append("")
    lines.append(f"orders.csv: {len(rows)} rows at {orders_csv}")
    interactions_csv = os.path.join(os.path.dirname(orders_csv), "interactions.csv")
    if os.path.exists(interactions_csv):
        with open(interactions_csv, newline="", encoding="utf-8") as f:
            lines.append(f"interactions.csv: {sum(1 for _ in f) - 1} rows at {interactions_csv}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
