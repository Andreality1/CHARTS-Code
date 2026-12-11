"""The hub's side of the shared-memory bridge to GoldOrderBridge.dll (layout version 2).

The layout here must match the comment and offsets in GoldOrderBridge.c.
Writers use a seqlock: the counter goes odd while writing and even when done.
The hub writes parameters, signals and the hub clock. The EA (through the DLL)
writes the heartbeat, the ack and the result. After each signal the hub rings a
Windows event (the mapping name plus "Signal"), which wakes the EA at once.
"""
import ctypes
import mmap
import os
import struct
import time
from ctypes import wintypes

MAP_NAME = "Local\\GoldOrderBridge"          # the live block the EA uses
TEST_MAP_NAME = "Local\\GoldOrderBridgeTest"  # used only by the tests
MAP_SIZE = 4096
MAGIC = 0x52424F47   # "GOBR"
LAYOUT = 2
PARAM_SLOTS = 16
SEQ_TRIES = 1000

OFF = {
    "magic": 0, "layout": 4, "param_seq": 8, "param_version": 12, "param_count": 16,
    "signal_seq": 20, "ack": 28, "heartbeat": 32, "result_seq": 36, "param_time": 40,
    "hub_time": 48, "params": 64, "signal": 256, "result": 512,
}
SIG = {"id": 0, "side": 4, "volume": 8, "sl": 16, "tp": 24, "created": 32, "written": 40}
RES = {"id": 0, "status": 4, "ticket": 8, "code": 12, "price": 16, "sl": 24, "tp": 32, "volume": 40,
       "written": 48, "read": 56, "sent": 64, "confirmed": 72, "when": 80}
RES_SIZE = 88

SIDE_BUY, SIDE_SELL = 1, 2
SIDE_NAMES = {SIDE_BUY: "buy", SIDE_SELL: "sell"}
STATUS_NAMES = {0: "none", 1: "placed", 2: "refused", 3: "broker_error", 4: "mismatch", 5: "closed"}

# Refusal codes the EA posts. The numbers must match the RF_ defines in GoldOrderEA.mq4.
REFUSAL_REASONS = {
    1: "symbol does not match the EA's symbol",
    2: "side is not BUY or SELL",
    3: "volume is outside the allowed range or not a 0.01 step",
    4: "a stop or take distance is negative",
    5: "stop or take is closer to the price than the broker allows",
    6: "max open trades reached",
    14: "that order is not open: it was already closed, or it is not one of this EA's orders",
    7: "daily loss limit reached",
    8: "signal is too old",
    10: "nothing is marked on the order page: switch on DEMO or REAL and tick its checkbox",
    11: "hub is not running",
    12: "bridge block is not open",
    13: "EA trading input is off",
}

PARAM_NAMES = ["trading_enabled", "volume", "max_volume", "max_open_trades", "max_daily_loss", "slippage_points",
               "order_account", "environment", "run_demo", "allow_demo", "run_real", "allow_real"]
DEFAULTS = {
    "trading_enabled": 0.0,   # nothing runs at the first start: a Run row on the order page switches it on
    "volume": 0.01,
    "max_volume": 0.05,
    "max_open_trades": 2.0,
    "max_daily_loss": 50.0,
    "slippage_points": 30.0,
    "order_account": 0.0,   # not used now: the hub does not check the account
    "environment": 0.0,     # which account type runs: 0 none, 1 DEMO, 2 REAL (worked out by the hub)
    "run_demo": 0.0,        # the DEMO toggle
    "allow_demo": 0.0,      # the DEMO checkbox: allow orders on this account
    "run_real": 0.0,        # the REAL toggle
    "allow_real": 0.0,      # the REAL checkbox: allow orders on this account
}


class BridgeError(Exception):
    pass


EVENT_MODIFY_STATE = 0x0002

if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.OpenEventW.restype = wintypes.HANDLE
    _kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    _kernel32.SetEvent.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
else:
    _kernel32 = None


def ring_event(name):
    """Rings the Windows event the EA sleeps on. Returns False when no EA has the event open, which means
    nothing is waiting for it."""
    if _kernel32 is None:
        return False
    handle = _kernel32.OpenEventW(EVENT_MODIFY_STATE, False, name)
    if not handle:
        return False
    try:
        return bool(_kernel32.SetEvent(handle))
    finally:
        _kernel32.CloseHandle(handle)


def now_us():
    """Microseconds on the same clock the DLL uses (QueryPerformanceCounter on Windows)."""
    return time.perf_counter() * 1_000_000.0


class Bridge:
    def __init__(self, name=MAP_NAME):
        self.name = name
        self.event_name = name + "Signal"      # the event the EA sleeps on; rung after each signal
        self.mem = mmap.mmap(-1, MAP_SIZE, tagname=name)
        # A writer that died mid-write leaves a counter odd; make it even again.
        for key in ("param_seq", "signal_seq", "result_seq"):
            self._repair_seq(key)
        if self._u32("magic") != MAGIC:
            self._write_defaults()

    # ---- raw access -------------------------------------------------------
    def _u32(self, key):
        return struct.unpack_from("<I", self.mem, OFF[key])[0]

    def _put_u32(self, key, value):
        struct.pack_into("<I", self.mem, OFF[key], value & 0xFFFFFFFF)

    def _begin(self, seq_key):
        self._put_u32(seq_key, self._u32(seq_key) + 1)

    def _end(self, seq_key):
        self._put_u32(seq_key, self._u32(seq_key) + 1)

    def _repair_seq(self, seq_key):
        if self._u32(seq_key) & 1:
            self._put_u32(seq_key, self._u32(seq_key) + 1)

    # ---- parameters -------------------------------------------------------
    def _store_params(self, values, version):
        packed = [float(values[name]) for name in PARAM_NAMES]
        packed += [0.0] * (PARAM_SLOTS - len(packed))
        self._begin("param_seq")
        struct.pack_into("<" + "d" * PARAM_SLOTS, self.mem, OFF["params"], *packed)
        self._put_u32("param_count", PARAM_SLOTS)
        self._put_u32("param_version", version)
        struct.pack_into("<q", self.mem, OFF["param_time"], int(time.time()))
        self._end("param_seq")

    def _write_defaults(self):
        self._store_params(DEFAULTS, 1)
        self._put_u32("layout", LAYOUT)
        self._put_u32("ack", 0)
        self._put_u32("magic", MAGIC)   # last: marks the block as ready

    def read_params(self):
        """Returns (version, {name: value}) from a consistent snapshot."""
        for _ in range(SEQ_TRIES):
            s1 = self._u32("param_seq")
            if s1 & 1:
                continue
            version = self._u32("param_version")
            values = struct.unpack_from("<" + "d" * PARAM_SLOTS, self.mem, OFF["params"])
            if self._u32("param_seq") == s1:
                return version, dict(zip(PARAM_NAMES, values))
        raise BridgeError("parameter block stayed busy")

    def publish_params(self, values):
        """Writes a full set of accepted values with the next version. Returns that version."""
        version = self._u32("param_version") + 1
        self._store_params(values, version)
        return version

    def restore_params(self, values, version):
        """Writes saved values with their saved version (used at startup)."""
        self._store_params(values, version)

    # ---- signals ----------------------------------------------------------
    def publish_signal(self, side, volume, sl=0.0, tp=0.0):
        """Writes one order request into the signal slot. Returns its id."""
        if side not in SIDE_NAMES:
            raise BridgeError("side must be 1 (buy) or 2 (sell)")
        base = OFF["signal"]
        sid = (struct.unpack_from("<I", self.mem, base + SIG["id"])[0] + 1) & 0xFFFFFFFF
        if sid == 0:
            sid = 1
        self._begin("signal_seq")
        struct.pack_into("<I", self.mem, base + SIG["id"], sid)
        struct.pack_into("<I", self.mem, base + SIG["side"], side)
        struct.pack_into("<d", self.mem, base + SIG["volume"], float(volume))
        struct.pack_into("<d", self.mem, base + SIG["sl"], float(sl))
        struct.pack_into("<d", self.mem, base + SIG["tp"], float(tp))
        struct.pack_into("<q", self.mem, base + SIG["created"], int(time.time()))
        struct.pack_into("<d", self.mem, base + SIG["written"], now_us())
        self._end("signal_seq")
        ring_event(self.event_name)            # wakes the EA at once; the signal is already in place
        return sid

    def read_signal(self):
        base = OFF["signal"]
        sid, side = struct.unpack_from("<II", self.mem, base)
        volume, sl, tp = struct.unpack_from("<ddd", self.mem, base + SIG["volume"])
        created = struct.unpack_from("<q", self.mem, base + SIG["created"])[0]
        written = struct.unpack_from("<d", self.mem, base + SIG["written"])[0]
        return {"id": sid, "side": SIDE_NAMES.get(side), "volume": volume, "sl": sl, "tp": tp,
                "created": created, "written_us": written}

    # ---- results (written by the EA through the DLL) ----------------------
    def read_result(self):
        """Returns the last posted result as a dict, or None if the EA has not posted one."""
        base = OFF["result"]
        for _ in range(SEQ_TRIES):
            s1 = self._u32("result_seq")
            if s1 & 1:
                continue
            raw = bytes(self.mem[base:base + RES_SIZE])
            if self._u32("result_seq") == s1:
                break
        else:
            raise BridgeError("result slot stayed busy")
        rid, status = struct.unpack_from("<II", raw, RES["id"])
        ticket, code = struct.unpack_from("<ii", raw, RES["ticket"])
        price, sl, tp, volume, written, read_us, sent_us, confirmed_us = struct.unpack_from(
            "<8d", raw, RES["price"])
        when = struct.unpack_from("<q", raw, RES["when"])[0]
        if rid == 0:
            return None
        return {
            "id": rid, "status": STATUS_NAMES.get(status, "unknown"), "status_code": status,
            "ticket": ticket, "code": code, "price": price, "sl": sl, "tp": tp, "volume": volume,
            "written_us": written, "read_us": read_us, "sent_us": sent_us, "confirmed_us": confirmed_us,
            "when": when,
        }

    # ---- hub liveness -----------------------------------------------------
    def touch_hub(self):
        """Stamps the block with the hub's clock. The EA refuses signals when this goes stale."""
        struct.pack_into("<q", self.mem, OFF["hub_time"], int(time.time()))

    def hub_age(self):
        """Seconds since the last touch, or None if the hub never touched the block."""
        stamp = struct.unpack_from("<q", self.mem, OFF["hub_time"])[0]
        if stamp <= 0:
            return None
        return int(time.time()) - stamp

    # ---- status -----------------------------------------------------------
    def status(self):
        sig = self.read_signal()
        return {
            "layout": self._u32("layout"),
            "param_version": self._u32("param_version"),
            "heartbeat": self._u32("heartbeat"),
            "ack": self._u32("ack"),
            "signal_id": sig["id"],
            "signal_pending": sig["id"] != 0 and self._u32("ack") != sig["id"],
            "hub_age": self.hub_age(),
        }

    def acknowledge(self, signal_id):
        """Only the EA acknowledges, through the DLL. This helper exists for tests."""
        self._put_u32("ack", signal_id)

    def close(self):
        self.mem.close()
