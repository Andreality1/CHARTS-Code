"""The hub's and the chart's side of the layout-4 shared block (see SHARED-MEMORY-V4.md and layout_v4.py).

Bridge4 keeps the method names of bridge.Bridge (status, publish_signal, read_result, read_params, ...), so the hub's
order logic stays the same. On top of that it has views the hub and the chart read the EA's sections with:
market_snapshot, trades_snapshot, bars_snapshot (the shapes the hub already serves), and orders(), closed(), bars(),
seq_snapshot() for the chart. Writers: the hub writes parameters, the order ring and the hub clock; the EA writes
everything else (through GoldOrderBridge4.dll). Readers never write.
"""
import ctypes
import mmap
import os
import struct
import threading
import time
from ctypes import wintypes

import NativeOrderLayout as L
from bridge import BridgeError, DEFAULTS, PARAM_NAMES, SIDE_NAMES, STATUS_NAMES, now_us, ring_event

if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
else:
    _kernel32 = None

SEQ_TRIES = 1000
SEC = {name: offset for name, (offset, _size) in L.SECTIONS.items()}
HDR, _ = L.field_table(L.HEADER)
PAR, _ = L.field_table(L.PARAMS)
MKT, MKT_SIZE = L.field_table(L.MARKET)
ARH, _ = L.field_table(L.ARRAY_HEAD)
BRH, _ = L.field_table(L.BARS_HEAD)
RGH, _ = L.field_table(L.RING_HEAD)
OPN, OPN_SIZE = L.field_table(L.OPEN_RECORD)
CLS, CLS_SIZE = L.field_table(L.CLOSED_RECORD)
BAR, BAR_SIZE = L.field_table(L.BAR_RECORD)
ORD, ORD_SIZE = L.field_table(L.ORDER_SLOT)
RES, RES_SIZE = L.field_table(L.RESULT_SLOT)
PERIOD_LABELS = {1: "M1", 5: "M5", 15: "M15", 30: "M30", 60: "H1", 240: "H4", 1440: "D1"}
SIDE_CODE = {1: "buy", 2: "sell"}


def _text(raw):
    return raw.split(b"\0", 1)[0].decode("ascii", "replace")


def _value(raw, offset, fmt):
    values = struct.unpack_from("<" + fmt, raw, offset)
    if fmt.endswith("s"):
        return _text(values[0])
    return values[0] if len(values) == 1 else values


def _clock(seconds):
    """Server seconds as text, the same form the file reader gives (zero means no time)."""
    if not seconds:
        return None
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(seconds))


def _record(raw, base, table):
    return {name: _value(raw, base + off, fmt) for name, (off, fmt) in table.items() if name not in ("seq", "pad")}


class Bridge4:
    def __init__(self, name=L.MAP_NAME, writer=True):
        self.name = name
        self.order_event = name + "OrderRung"
        self.state_event = name + "StateRung"
        self.mem = mmap.mmap(-1, L.TOTAL_SIZE, tagname=name)
        self._lock = threading.Lock()
        self._pending_records = []        # results drained but not yet taken by the record writer
        self._last_result = None
        self._requests = {}               # order id -> what was asked, to attach to its outcome
        self._state_handle = None         # the state event, opened on first wait (the EA creates it)
        self._last_sid = (int(time.time()) % 100000) * 100   # ids keep counting up across hub restarts
        if writer:
            for seq in (SEC["params"], SEC["market"], SEC["orders"], SEC["closed"], SEC["bars"]):
                if self._u32(seq) & 1:             # a writer died mid-write: make the counter even again
                    self._put_u32(seq, self._u32(seq) + 1)
            if self._u32(self._h("magic")) != L.MAGIC:
                self._write_defaults()

    # ---- raw access ---------------------------------------------------------------------------------------------
    def _h(self, field):
        return SEC["header"] + HDR[field][0]

    def _u32(self, off):
        return struct.unpack_from("<I", self.mem, off)[0]

    def _put_u32(self, off, value):
        struct.pack_into("<I", self.mem, off, value & 0xFFFFFFFF)

    def _put_i64(self, off, value):
        struct.pack_into("<q", self.mem, off, int(value))

    def _seq_begin(self, seq):
        self._put_u32(seq, self._u32(seq) + 1)

    def _seq_end(self, seq):
        self._put_u32(seq, self._u32(seq) + 1)

    def _read_section(self, seq, reader):
        """Runs reader() between two equal, even reads of the section's counter (a seqlock read)."""
        for _ in range(SEQ_TRIES):
            s1 = self._u32(seq)
            if s1 & 1:
                continue
            data = reader()
            if self._u32(seq) == s1:
                return data
        raise BridgeError("the shared block stayed busy")

    # ---- set-up and status --------------------------------------------------------------------------------------
    def layout_ok(self):
        return self._u32(self._h("magic")) == L.MAGIC and self._u32(self._h("layout")) == L.LAYOUT

    def _store_params(self, values, version):
        packed = [float(values.get(name, 0.0)) for name in PARAM_NAMES]
        packed += [0.0] * (L.PARAM_SLOTS - len(packed))
        base = SEC["params"]
        self._seq_begin(base + PAR["seq"][0])
        struct.pack_into("<" + "d" * L.PARAM_SLOTS, self.mem, base + PAR["values"][0], *packed)
        self._put_u32(base + PAR["count"][0], L.PARAM_SLOTS)
        self._put_u32(base + PAR["version"][0], version)
        self._seq_end(base + PAR["seq"][0])

    def _write_defaults(self):
        self._store_params(DEFAULTS, 1)
        self._put_u32(self._h("layout"), L.LAYOUT)
        self._put_u32(self._h("total_size"), L.TOTAL_SIZE)
        self._put_u32(self._h("abi"), L.ABI)
        self._put_u32(self._h("magic"), L.MAGIC)   # last: marks the block as ready

    def read_params(self):
        """Returns (version, {name: value}) from a consistent snapshot."""
        base = SEC["params"]

        def read():
            version = self._u32(base + PAR["version"][0])
            values = struct.unpack_from("<" + "d" * L.PARAM_SLOTS, self.mem, base + PAR["values"][0])
            return version, dict(zip(PARAM_NAMES, values))

        return self._read_section(base + PAR["seq"][0], read)

    def publish_params(self, values):
        """Writes a full set of accepted values with the next version. Returns that version."""
        version = self._u32(SEC["params"] + PAR["version"][0]) + 1
        self._store_params(values, version)
        return version

    def restore_params(self, values, version):
        self._store_params(values, version)

    def status(self):
        head, tail = self._ring_counters(SEC["order_ring"])
        pending = head != tail
        return {
            "layout": self._u32(self._h("layout")),
            "param_version": self._u32(SEC["params"] + PAR["version"][0]),
            "heartbeat": self._u32(self._h("ea_heartbeat")),
            "ack": tail,
            "signal_id": self._last_sid,
            "signal_pending": pending,
            "hub_age": self.hub_age(),
            "state_epoch": self._u32(self._h("state_epoch")),
        }

    def touch_hub(self):
        """Stamps the block with the hub's clock. The EA refuses orders when this goes stale."""
        self._put_i64(self._h("hub_time"), time.time())
        self._put_u32(self._h("hub_heartbeat"), self._u32(self._h("hub_heartbeat")) + 1)

    def hub_age(self):
        stamp = struct.unpack_from("<q", self.mem, self._h("hub_time"))[0]
        if stamp <= 0:
            return None
        return int(time.time()) - stamp

    # ---- orders: the hub writes the order ring, the EA takes from it -----------------------------------------
    def _ring_counters(self, ring):
        return self._u32(ring + RGH["head"][0]), self._u32(ring + RGH["tail"][0])

    def publish_signal(self, side, volume, sl=0.0, tp=0.0):
        """Queues one order. volume 0 is a close: the ticket goes in sl. Returns the order id."""
        if side not in SIDE_NAMES:
            raise BridgeError("side must be 1 (buy) or 2 (sell)")
        ring = SEC["order_ring"]
        with self._lock:
            head, tail = self._ring_counters(ring)
            if ((head - tail) & 0xFFFFFFFF) >= L.ORDER_SLOTS:
                self._put_u32(ring + RGH["overflow"][0], self._u32(ring + RGH["overflow"][0]) + 1)
                raise BridgeError("the order queue is full: wait for the EA to take the orders")
            sid = self._last_sid + 1
            if sid > 0xFFFFFFFE:
                sid = 1
            self._last_sid = sid
            close = float(volume) == 0.0
            self._requests[sid] = (side, float(volume), None if close else float(sl), None if close else float(tp))
            if len(self._requests) > 1000:
                self._requests.pop(next(iter(self._requests)))
            off = ring + L.HEAD + (head % L.ORDER_SLOTS) * ORD_SIZE
            struct.pack_into("<I", self.mem, off + ORD["id"][0], sid)
            struct.pack_into("<I", self.mem, off + ORD["kind"][0], 2 if close else 1)
            struct.pack_into("<I", self.mem, off + ORD["side"][0], side)
            struct.pack_into("<d", self.mem, off + ORD["volume"][0], float(volume))
            struct.pack_into("<d", self.mem, off + ORD["stop_distance"][0], float(0.0 if close else sl))
            struct.pack_into("<d", self.mem, off + ORD["take_distance"][0], float(0.0 if close else tp))
            struct.pack_into("<q", self.mem, off + ORD["ticket"][0], int(sl) if close else 0)
            struct.pack_into("<q", self.mem, off + ORD["created"][0], int(time.time()))
            struct.pack_into("<d", self.mem, off + ORD["written_us"][0], now_us())
            self._put_u32(ring + RGH["head"][0], head + 1)     # last: the slot is complete before the EA sees it
        ring_event(self.order_event)                          # wakes an EA that waits on the event (optional)
        return sid

    def read_signal(self):
        """The oldest order still waiting for the EA, or None."""
        ring = SEC["order_ring"]
        head, tail = self._ring_counters(ring)
        if head == tail:
            return None
        off = ring + L.HEAD + (tail % L.ORDER_SLOTS) * ORD_SIZE
        raw = bytes(self.mem[off:off + ORD_SIZE])
        return {"id": _value(raw, ORD["id"][0], "I"), "side": SIDE_CODE.get(_value(raw, ORD["side"][0], "I")),
                "volume": _value(raw, ORD["volume"][0], "d"), "sl": _value(raw, ORD["stop_distance"][0], "d"),
                "tp": _value(raw, ORD["take_distance"][0], "d"), "created": _value(raw, ORD["created"][0], "q"),
                "written_us": _value(raw, ORD["written_us"][0], "d")}

    # ---- results: the EA posts them, the hub drains them --------------------------------------------------------
    def _result_at(self, off):
        raw = bytes(self.mem[off:off + RES_SIZE])
        status = _value(raw, RES["status"][0], "I")
        return {"id": _value(raw, RES["id"][0], "I"), "status": STATUS_NAMES.get(status, "unknown"),
                "status_code": status, "ticket": _value(raw, RES["ticket"][0], "q"),
                "code": _value(raw, RES["code"][0], "I"), "price": _value(raw, RES["price"][0], "d"),
                "sl": _value(raw, RES["sl"][0], "d"), "tp": _value(raw, RES["tp"][0], "d"),
                "volume": _value(raw, RES["volume"][0], "d"), "written_us": _value(raw, RES["written_us"][0], "d"),
                "read_us": _value(raw, RES["read_us"][0], "d"), "sent_us": _value(raw, RES["sent_us"][0], "d"),
                "confirmed_us": _value(raw, RES["confirmed_us"][0], "d"), "when": _value(raw, RES["when"][0], "q"),
                "kind": _value(raw, RES["kind"][0], "I")}

    def drain_results(self):
        """Takes every outcome the EA has posted since the last call. Returns them, oldest first."""
        out = []
        ring = SEC["result_ring"]
        with self._lock:
            head, tail = self._ring_counters(ring)
            while ((head - tail) & 0xFFFFFFFF) and len(out) < L.RESULT_SLOTS:
                res = self._result_at(ring + L.HEAD + (tail % L.RESULT_SLOTS) * RES_SIZE)
                req = self._requests.pop(res["id"], None)
                res["side"] = SIDE_CODE.get(req[0]) if req else None
                res["requested_volume"] = req[1] if req else None
                res["requested_stop"] = req[2] if req else None
                res["requested_take"] = req[3] if req else None
                out.append(res)
                tail = (tail + 1) & 0xFFFFFFFF
                self._put_u32(ring + RGH["tail"][0], tail)
            if out:
                self._last_result = out[-1]
                self._pending_records.extend(out)
        return out

    def take_records(self):
        """Outcomes drained but not yet taken by the record writer. Each outcome is returned once."""
        with self._lock:
            out, self._pending_records = self._pending_records, []
        return out

    def read_result(self):
        """The newest outcome the EA has posted, or None."""
        self.drain_results()
        return self._last_result

    # ---- views the hub and the chart read ------------------------------------------------------------------------
    def market(self):
        base = SEC["market"]

        def read():
            raw = bytes(self.mem[base:base + MKT_SIZE])
            return _record(raw, 0, MKT)

        data = self._read_section(base + MKT["seq"][0], read)
        data["state_epoch"] = self._u32(self._h("state_epoch"))
        data["ea_heartbeat"] = self._u32(self._h("ea_heartbeat"))
        data["ea_version"] = self._u32(self._h("ea_version"))
        data["ea_started"] = struct.unpack_from("<q", self.mem, self._h("ea_started"))[0]
        return data

    def market_snapshot(self, max_age, m=None):
        """The shape the hub serves as /api/market (the same fields as the file reader)."""
        m = m or self.market()
        age = (now_us() - m["updated_us"]) / 1e6 if m["updated_us"] else None
        if age is None:
            return {"fresh": False}
        period = int(m["period_min"])
        server_time = int(m["server_time"]) or None
        last_tick_age = (server_time - m["tick_msc"] / 1000.0) if server_time and m["tick_msc"] else 0.0
        return {
            "fresh": age <= max_age, "age_seconds": round(age, 1), "symbol": m["symbol"],
            "bid": m["bid"], "ask": m["ask"], "last_tick_age_s": round(last_tick_age, 1),
            "demo": bool(m["demo"]), "account_currency": m["currency"], "account": int(m["account"]) or None,
            "ea_trading": bool(m["ea_trading"]), "server_time": server_time,
            "server_offset_seconds": int(m["server_offset_s"]), "period_minutes": period,
            "period": PERIOD_LABELS.get(period, f"{period} min"), "ea_version": int(m["ea_version"]),
            "ea_started": int(m["ea_started"]) or None,
        }

    def orders(self):
        """Open positions of this EA, as dicts (side as buy or sell). Seqlock-consistent."""
        base = SEC["orders"]

        def read():
            head = bytes(self.mem[base:base + L.HEAD])
            count = min(_value(head, ARH["count"][0], "I"), L.MAX_OPEN)
            raw = bytes(self.mem[base:base + L.HEAD + count * OPN_SIZE])
            return [_record(raw, L.HEAD + i * OPN_SIZE, OPN) for i in range(count)]

        return self._read_section(base + ARH["seq"][0], read)

    def closed(self):
        """Closed trades of this EA, newest first. Seqlock-consistent."""
        base = SEC["closed"]

        def read():
            head = bytes(self.mem[base:base + L.HEAD])
            count = min(_value(head, ARH["count"][0], "I"), L.MAX_CLOSED)
            raw = bytes(self.mem[base:base + L.HEAD + count * CLS_SIZE])
            return [_record(raw, L.HEAD + i * CLS_SIZE, CLS) for i in range(count)]

        return self._read_section(base + ARH["seq"][0], read)

    def bars(self):
        """Closed candles, oldest first: (period_min, last_bar_time, [dict]). Seqlock-consistent."""
        base = SEC["bars"]

        def read():
            head = bytes(self.mem[base:base + L.HEAD])
            count = min(_value(head, BRH["count"][0], "I"), L.MAX_BARS)
            raw = bytes(self.mem[base:base + L.HEAD + count * BAR_SIZE])
            items = [_record(raw, L.HEAD + i * BAR_SIZE, BAR) for i in range(count)]
            return _value(raw, BRH["period_min"][0], "I"), _value(raw, BRH["last_bar_time"][0], "q"), items

        return self._read_section(base + BRH["seq"][0], read)

    def section_updated_us(self, name):
        """When the section was last written, on the QueryPerformanceCounter clock (microseconds)."""
        field = BRH if name == "bars" else ARH
        return struct.unpack_from("<d", self.mem, SEC[name] + field["updated_us"][0])[0]

    def seq_snapshot(self):
        """The change counters a reader compares to know what moved: cheap to read on every poll."""
        return {"state": self._u32(self._h("state_epoch")), "market": self._u32(SEC["market"]),
                "orders": self._u32(SEC["orders"]), "closed": self._u32(SEC["closed"]),
                "bars": self._u32(SEC["bars"]), "params": self._u32(SEC["params"])}

    def open_view(self, max_age):
        """The open trades with the price now: the bid for a buy (what it closes at), the ask for a sell. The EA
        writes the market and the open trades on every tick, so these are the same tick's prices and profit."""
        m = self.market()
        snap = self.market_snapshot(max_age, m)
        have_price = bool(m["updated_us"])
        rows = []
        for item in self.orders():
            row = self._trade_row(item, "OPEN")
            row["price_now"] = (m["bid"] if row["side"] == "buy" else m["ask"]) if have_price else None
            rows.append(row)
        return {"fresh": bool(snap.get("fresh")), "age_seconds": snap.get("age_seconds"), "open": rows}

    def closed_view(self):
        """The closed trades of this EA, newest first, in the file reader's form."""
        return [self._trade_row(item, "CLOSED") for item in self.closed()]

    def trades_snapshot(self, max_age):
        """The shape the hub serves as /api/trades: open and closed trades of this EA, in the file reader's form."""
        view = self.open_view(max_age)
        return {"fresh": view["fresh"], "age_seconds": view["age_seconds"], "open": view["open"],
                "closed": self.closed_view(), "time_zone": "MT5 server time", "placed": []}

    @staticmethod
    def _trade_row(item, state):
        """One trade in the file reader's shape. Times are MT5 server seconds (text and number)."""
        open_at = int(item["open_time"]) or None
        close_at = int(item.get("close_time", 0)) or None
        return {"ticket": int(item["ticket"]), "side": SIDE_CODE.get(int(item["side"])),
                "lots": float(item["volume"]), "open_time": _clock(open_at), "open_at": open_at,
                "open_price": float(item["open_price"]), "stop_loss": float(item["sl"]) or None,
                "take_profit": float(item["tp"]) or None, "close_time": _clock(close_at), "close_at": close_at,
                "close_price": (float(item["close_price"]) or None) if state == "CLOSED" else None,
                "profit": float(item["profit"]), "comment": item["comment"], "state": state.lower()}

    def bars_snapshot(self, max_age):
        m = self.market_snapshot(max_age)
        period, last, items = self.bars()
        return {"fresh": bool(m.get("fresh")), "age_seconds": m.get("age_seconds"),
                "items": [{"time": i["time"], "open": i["open"], "high": i["high"], "low": i["low"],
                           "close": i["close"]} for i in items]}

    def wait_state(self, timeout_ms):
        """Sleeps until the EA rings the state event (after a publish, a taken order or an outcome), or the timeout.
        The thread uses no CPU while it waits. Returns True when the event was rung."""
        if _kernel32 is None:
            time.sleep(timeout_ms / 1000.0)
            return False
        if self._state_handle is None:
            self._state_handle = _kernel32.CreateEventW(None, False, False, self.state_event)
        return _kernel32.WaitForSingleObject(self._state_handle, int(timeout_ms)) == 0

    def close(self):
        self.mem.close()
