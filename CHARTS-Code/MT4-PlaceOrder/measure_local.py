"""Measures the local part of the order path on this PC. Uses the TEST mapping only,
so the live parameter block is never touched.

What it measures (64-bit test DLL, same code as the MT4 build):
  http_post_ms         website side: POST /api/signal until the hub answers (validate and write)
  written_to_read_us   the hub writes the signal and rings its event -> a separate process, waiting on
                       that event the way the EA now does, wakes and reads the signal through the DLL.
  post_us              the DLL calls that report a result and acknowledge it
  confirm_get_ms       GET /api/confirmation once the result is posted
  idle_call_us         one GB_ReadSignal call when nothing is waiting

It does NOT measure the MT4 order round trip to the broker (order sent -> confirmed).
That needs the demo EA running. The EA records it in its own stamps.

Usage:  python measure_local.py [number_of_signals]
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bridge as B  # noqa: E402
import hub as H  # noqa: E402

DLL = HERE / "build" / "GoldOrderBridge_test_x64.dll"


def run_child(dll_path, n):
    """The EA's side: waits for the hub's ring, reads each signal through the DLL and reports back, as the EA does."""
    import ctypes
    dll = ctypes.CDLL(dll_path)
    dp = ctypes.POINTER(ctypes.c_double)
    ip = ctypes.POINTER(ctypes.c_int)
    dll.GB_ReadSignal.argtypes = [ip, ip, dp, dp, dp, ip, dp]
    dll.GB_PostResult.argtypes = [ctypes.c_int] * 4 + [ctypes.c_double] * 8
    dll.GB_NowUs.restype = ctypes.c_double
    if dll.GB_Open() != 1:
        raise SystemExit("reader: GB_Open failed")
    sid, side, created = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
    vol, sl, tp, written = ctypes.c_double(), ctypes.c_double(), ctypes.c_double(), ctypes.c_double()
    args = (ctypes.byref(sid), ctypes.byref(side), ctypes.byref(vol), ctypes.byref(sl),
            ctypes.byref(tp), ctypes.byref(created), ctypes.byref(written))
    calls = 20000
    t = time.perf_counter()
    for _ in range(calls):
        dll.GB_ReadSignal(*args)
    idle_us = (time.perf_counter() - t) / calls * 1e6
    print(f"ready {idle_us:.3f}", flush=True)
    dll.GB_WaitSignal.argtypes = [ctypes.c_int]
    dll.GB_WaitSignal.restype = ctypes.c_int
    rows = []
    for _ in range(int(n)):
        while dll.GB_ReadSignal(*args) != 1:
            dll.GB_WaitSignal(1000)            # sleeps until the hub rings the event: no spinning
        read_us = dll.GB_NowUs()
        post_start = dll.GB_NowUs()
        dll.GB_PostResult(sid.value, 1, 1000000 + sid.value, 0, 4100.0, sl.value, tp.value, vol.value,
                          written.value, read_us, post_start, dll.GB_NowUs())
        dll.GB_Ack(sid.value)
        rows.append({"id": sid.value, "written_to_read_us": read_us - written.value,
                     "post_us": dll.GB_NowUs() - post_start})
    print(json.dumps(rows), flush=True)
    dll.GB_Close()


def summary(label, values, unit):
    values = sorted(values)
    p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
    print(f"{label:<44} n={len(values):<5} median {statistics.median(values):>10.1f} {unit}"
          f"   p95 {p95:>10.1f} {unit}   max {values[-1]:>10.1f} {unit}")


def run_parent(n):
    if not DLL.exists():
        raise SystemExit("Build first: run build.bat (needs build\\GoldOrderBridge_test_x64.dll)")
    market = os.path.join(tempfile.mkdtemp(), "market.csv")
    with open(market, "w", encoding="ascii", newline="") as f:
        f.write("unix_utc,symbol,bid,ask,spread,point,digits,stop_level_points,min_lot,lot_step,"
                "lot_size,account_currency,demo,last_tick_age_s,account,ea_trading\r\n")
        f.write(f"{int(time.time())},XAUUSDm,4100.00000,4100.30000,0.30000,0.01000000,2,500,"
                "0.0100,0.0100,100.00,USD,1,0.4,5555,1\r\n")
    cfg = {"host": "127.0.0.1", "port": 0, "mapping_name": B.TEST_MAP_NAME,
           "params_file": os.path.join(tempfile.mkdtemp(), "params.json"),
           "market_file": market, "market_max_age_seconds": 600,
           "heartbeat_timeout_seconds": 10}
    hub = H.Hub(cfg)
    server = H.ThreadingHTTPServer(("127.0.0.1", 0), H.make_handler())
    server.hub = hub
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    hub.update({"run_demo": True})
    hub.update({"allow_demo": True})
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--child", str(DLL), str(n)],
                             stdout=subprocess.PIPE, text=True)
    post_ms, get_ms = [], []

    def call(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request(method, path, body, {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"})
        resp = conn.getresponse()
        data = json.loads(resp.read() or b"{}")
        conn.close()
        return resp.status, data

    try:
        idle_us = float(child.stdout.readline().split()[1])
        body = json.dumps({"side": "buy", "volume": 0.01, "stop_distance": 10.0, "take_distance": 10.0})
        for _ in range(n):
            t0 = time.perf_counter()
            status, data = call("POST", "/api/signal", body)
            post_ms.append((time.perf_counter() - t0) * 1000)
            if status != 200:
                raise SystemExit(f"signal refused: {status} {data}")
            sid = data["signal_id"]
            deadline = time.perf_counter() + 5
            while hub.bridge.status()["ack"] != sid:
                if time.perf_counter() > deadline:
                    raise SystemExit("the reader did not acknowledge in time")
            t1 = time.perf_counter()
            status, conf = call("GET", "/api/confirmation")
            get_ms.append((time.perf_counter() - t1) * 1000)
            if conf.get("status") != "placed" or conf.get("signal_id") != sid:
                raise SystemExit(f"unexpected confirmation: {conf}")
        out, _ = child.communicate(timeout=120)
        rows = json.loads(out.strip().splitlines()[-1])
    finally:
        server.shutdown()
        server.server_close()
        hub.bridge.close()
        if child.poll() is None:
            child.kill()

    print(f"Local path, {n} signals, all placed and confirmed on the test block\n")
    summary("website POST /api/signal (HTTP, localhost)", post_ms, "ms")
    summary("hub rings -> reader wakes and reads (DLL)", [r["written_to_read_us"] for r in rows], "us")
    summary("DLL post result + ack", [r["post_us"] for r in rows], "us")
    summary("GET /api/confirmation (HTTP, localhost)", get_ms, "ms")
    print(f"{'DLL idle call (nothing waiting)':<44} {idle_us:.2f} us per call")


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--child":
        run_child(sys.argv[2], sys.argv[3])
    else:
        run_parent(int(sys.argv[1]) if len(sys.argv) > 1 else 200)
