"""Tests for the bridge, the DLL, the hub and the order page. They use their own mapping name,
so the live block is never touched. The DLL tests need build\\GoldOrderBridge_test_x64.dll
(run build.bat first); they are skipped if it is missing."""
import ctypes
import http.client
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bridge as B  # noqa: E402
import hub as H  # noqa: E402

DLL_PATH = HERE / "build" / "GoldOrderBridge_test_x64.dll"
TEST_MAP = B.TEST_MAP_NAME
NEEDS_DLL = unittest.skipUnless(DLL_PATH.exists(), "build the test DLL first (build.bat)")


def write_market(path, unix_utc=None, bid=4100.0, ask=4100.3):
    """A price row in the same format GoldOrderEA writes."""
    stamp = int(time.time()) if unix_utc is None else unix_utc
    with open(path, "w", encoding="ascii", newline="") as f:
        f.write("unix_utc,symbol,bid,ask,last_tick_age_s,demo,account_currency\r\n")
        f.write(f"{stamp},XAUUSDm,{bid:.5f},{ask:.5f},0.4,1,USD\r\n")


def temp_config(**overrides):
    folder = tempfile.mkdtemp()
    market = os.path.join(folder, "market.csv")
    write_live_market(market, account=5555)     # the row GoldOrderEA writes, for account 5555
    cfg = {
        "host": "127.0.0.1",
        "port": 0,
        "mapping_name": TEST_MAP,
        "params_file": os.path.join(folder, "params.json"),
        "market_file": market,
        "heartbeat_timeout_seconds": 10,
    }
    cfg.update(overrides)
    return cfg


def arm(hub, kind="demo"):
    """What the order page does for one account type: its toggle on, then its checkbox ticked. The checkbox records
    the account MT5 is logged into, so MT5 must be on that account type first."""
    for name in (f"run_{kind}", f"allow_{kind}"):
        version, errors = hub.update({name: True})
        if version is None:
            raise AssertionError(f"{name} refused: {errors}")


def start_server(hub):
    server = H.ThreadingHTTPServer(("127.0.0.1", 0), H.make_handler())
    server.hub = hub
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.b = B.Bridge(TEST_MAP)

    def tearDown(self):
        self.b.close()

    def test_defaults_written_on_first_open(self):
        version, values = self.b.read_params()
        self.assertEqual(version, 1)
        self.assertEqual(values["trading_enabled"], 0.0)     # nothing runs at the first start
        self.assertAlmostEqual(values["volume"], 0.01)
        self.assertEqual(values["max_open_trades"], 2.0)

    def test_publish_bumps_version(self):
        version = self.b.publish_params(dict(B.DEFAULTS, volume=0.02))
        self.assertEqual(version, 2)
        self.assertAlmostEqual(self.b.read_params()[1]["volume"], 0.02)

    def test_restore_keeps_saved_version(self):
        self.b.restore_params(dict(B.DEFAULTS, volume=0.03), 7)
        self.assertEqual(self.b.read_params()[0], 7)

    def test_odd_counter_is_repaired_on_open(self):
        self.b._put_u32("param_seq", 7)       # a writer died mid-write
        second = B.Bridge(TEST_MAP)
        self.assertEqual(second._u32("param_seq") % 2, 0)
        second.close()

    def test_order_round_trip_in_python(self):
        sid = self.b.publish_signal(B.SIDE_SELL, 0.02, 10.0, 12.0)
        sig = self.b.read_signal()
        self.assertEqual(sig["id"], sid)
        self.assertEqual(sig["side"], "sell")
        self.assertAlmostEqual(sig["volume"], 0.02)
        self.assertEqual((sig["sl"], sig["tp"]), (10.0, 12.0))
        self.assertAlmostEqual(sig["written_us"], B.now_us(), delta=5_000_000)
        self.assertEqual(self.b.publish_signal(B.SIDE_BUY, 0.01), sid + 1)

    def test_bad_side_refused(self):
        with self.assertRaises(B.BridgeError):
            self.b.publish_signal(3, 0.01)

    def test_pending_until_acknowledged(self):
        sid = self.b.publish_signal(B.SIDE_BUY, 0.01, 10.0, 10.0)
        self.assertTrue(self.b.status()["signal_pending"])
        self.b.acknowledge(sid)
        self.assertFalse(self.b.status()["signal_pending"])

    def test_no_result_before_the_ea_posts(self):
        self.assertIsNone(self.b.read_result())

    def test_hub_age_none_until_touched_then_fresh(self):
        self.assertIsNone(self.b.hub_age())
        self.b.touch_hub()
        self.assertIn(self.b.hub_age(), (0, 1))
        self.assertEqual(self.b.status()["hub_age"], self.b.hub_age())


@NEEDS_DLL
class DllTests(unittest.TestCase):
    def setUp(self):
        self.b = B.Bridge(TEST_MAP)
        self.dll = ctypes.CDLL(str(DLL_PATH))
        self.dll.GB_ReadParams.argtypes = [ctypes.POINTER(ctypes.c_double), ctypes.c_int]
        dp = ctypes.POINTER(ctypes.c_double)
        ip = ctypes.POINTER(ctypes.c_int)
        self.dll.GB_ReadSignal.argtypes = [ip, ip, dp, dp, dp, ip, dp]
        self.dll.GB_PostResult.argtypes = [ctypes.c_int] * 4 + [ctypes.c_double] * 8
        self.dll.GB_NowUs.restype = ctypes.c_double
        self.assertEqual(self.dll.GB_Open(), 1)

    def tearDown(self):
        self.dll.GB_Close()
        self.b.close()

    def read_dll_params(self):
        arr = (ctypes.c_double * 16)()
        version = self.dll.GB_ReadParams(arr, 16)
        return version, list(arr)

    def read_dll_signal(self):
        sid, side, created = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        vol, sl, tp, written = ctypes.c_double(), ctypes.c_double(), ctypes.c_double(), ctypes.c_double()
        new = self.dll.GB_ReadSignal(ctypes.byref(sid), ctypes.byref(side), ctypes.byref(vol),
                                     ctypes.byref(sl), ctypes.byref(tp), ctypes.byref(created),
                                     ctypes.byref(written))
        return new, sid.value, side.value, vol.value, sl.value, tp.value, created.value, written.value

    def test_abi_version_3(self):
        self.assertEqual(self.dll.GB_Version(), 3)

    def test_dll_reads_the_block_defaults(self):
        version, arr = self.read_dll_params()
        self.assertEqual(version, 1)
        self.assertEqual(arr[0], 0.0)              # nothing runs at the first start
        self.assertAlmostEqual(arr[1], 0.01)

    def test_dll_sees_python_parameters(self):
        self.b.publish_params(dict(B.DEFAULTS, trading_enabled=0.0, volume=0.02))
        version, arr = self.read_dll_params()
        self.assertEqual(version, 2)
        self.assertEqual(arr[0], 0.0)
        self.assertAlmostEqual(arr[1], 0.02)

    def test_signal_flow_and_ack(self):
        sid = self.b.publish_signal(B.SIDE_BUY, 0.01, 10.0, 10.0)
        new, got_id, side, vol, stop_d, take_d, created, written = self.read_dll_signal()
        self.assertEqual((new, got_id, side), (1, sid, 1))
        self.assertAlmostEqual(vol, 0.01)
        self.assertEqual((stop_d, take_d), (10.0, 10.0))
        self.assertAlmostEqual(created, time.time(), delta=5)
        self.assertAlmostEqual(written, B.now_us(), delta=5_000_000)
        self.assertEqual(self.dll.GB_Ack(sid), 1)
        self.assertEqual(self.read_dll_signal()[0], 0)        # acknowledged: not new again
        self.assertEqual(self.b.status()["ack"], sid)
        new_id = self.b.publish_signal(B.SIDE_SELL, 0.01, 10.0, 10.0)
        self.assertEqual(self.read_dll_signal()[:2], (1, new_id))

    def test_heartbeat_counts(self):
        for _ in range(3):
            self.dll.GB_Heartbeat()
        self.assertEqual(self.b.status()["heartbeat"], 3)

    def test_hub_age_seen_by_dll(self):
        self.assertEqual(self.dll.GB_HubAge(), -1)       # the hub has not started
        self.b.touch_hub()
        self.assertIn(self.dll.GB_HubAge(), (0, 1))
        struct.pack_into("<q", self.b.mem, B.OFF["hub_time"], 1000)   # a stamp from long ago
        self.assertGreater(self.dll.GB_HubAge(), 100)

    def test_dll_clock_matches_python_clock(self):
        self.assertAlmostEqual(self.dll.GB_NowUs(), B.now_us(), delta=2_000_000)

    def test_result_posted_by_dll_is_read_by_python(self):
        ok = self.dll.GB_PostResult(7, 1, 12345, 0, 4100.5, 4090.0, 4110.0, 0.02,
                                    1000.0, 2000.0, 3000.0, 4000.0)
        self.assertEqual(ok, 1)
        res = self.b.read_result()
        self.assertEqual(res["id"], 7)
        self.assertEqual(res["status"], "placed")
        self.assertEqual(res["ticket"], 12345)
        self.assertAlmostEqual(res["price"], 4100.5)
        self.assertAlmostEqual(res["volume"], 0.02)
        self.assertEqual((res["written_us"], res["read_us"], res["sent_us"], res["confirmed_us"]),
                         (1000.0, 2000.0, 3000.0, 4000.0))

    def test_second_process_reads_the_same_block(self):
        self.b.publish_params(dict(B.DEFAULTS, volume=0.04))
        code = (
            "import ctypes\n"
            f"d = ctypes.CDLL(r'{DLL_PATH}')\n"
            "assert d.GB_Open() == 1\n"
            "arr = (ctypes.c_double * 16)()\n"
            "v = d.GB_ReadParams(arr, 16)\n"
            "print(v, round(arr[1], 4))\n"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split(), ["2", "0.04"])


class RingTests(unittest.TestCase):
    def test_publishing_works_when_no_ea_has_the_event_open(self):
        b = B.Bridge(TEST_MAP)
        try:
            self.assertGreater(b.publish_signal(B.SIDE_BUY, 0.01), 0)
        finally:
            b.close()


@NEEDS_DLL
class TriggerTests(unittest.TestCase):
    """The hub rings an event after it writes a signal; the EA's GB_WaitSignal sleeps until then."""

    def setUp(self):
        self.dll = ctypes.CDLL(str(DLL_PATH))
        self.dll.GB_WaitSignal.argtypes = [ctypes.c_int]
        self.dll.GB_WaitSignal.restype = ctypes.c_int
        self.assertEqual(self.dll.GB_Open(), 1)
        self.b = B.Bridge(TEST_MAP)

    def tearDown(self):
        self.dll.GB_Close()
        self.b.close()

    def test_wait_gives_up_after_the_timeout_when_nothing_is_rung(self):
        start = time.monotonic()
        self.assertEqual(self.dll.GB_WaitSignal(50), 0)
        self.assertGreaterEqual(time.monotonic() - start, 0.04)

    def test_a_ring_from_the_hub_wakes_the_wait_at_once(self):
        seen = {}

        def wait_for_ring():
            seen["rung"] = self.dll.GB_WaitSignal(5000)
            seen["woke"] = time.monotonic()

        thread = threading.Thread(target=wait_for_ring)
        thread.start()
        time.sleep(0.1)                                  # the wait is already sleeping
        rung_at = time.monotonic()
        self.b.publish_signal(B.SIDE_BUY, 0.01)
        thread.join(10)
        self.assertEqual(seen.get("rung"), 1)
        self.assertLess(seen["woke"] - rung_at, 0.5)

    def test_a_ring_nobody_waited_for_is_kept_for_the_next_wait(self):
        self.b.publish_signal(B.SIDE_SELL, 0.01)
        self.assertEqual(self.dll.GB_WaitSignal(0), 1)
        self.assertEqual(self.dll.GB_WaitSignal(0), 0)


class ValidationTests(unittest.TestCase):
    def test_valid_values_pass(self):
        merged, errors = H.validate(dict(B.DEFAULTS), {"volume": 0.02, "run_demo": False})
        self.assertEqual(errors, {})
        self.assertAlmostEqual(merged["volume"], 0.02)
        self.assertEqual(merged["run_demo"], 0.0)

    def test_rejections(self):
        cases = {
            "volume": [0, 0.005, 0.015, 2.0, "abc", True, float("nan")],
            "max_open_trades": [0, 2.5, 11],
            "max_daily_loss": [0, 20000],
            "run_demo": ["yes", 2],
            "slippage_points": [-1, 500],
        }
        for name, bad_values in cases.items():
            for bad in bad_values:
                _, errors = H.validate(dict(B.DEFAULTS), {name: bad})
                self.assertIn(name, errors, f"{name}={bad!r} should be refused")

    def test_unknown_parameter_refused(self):
        _, errors = H.validate(dict(B.DEFAULTS), {"lot_size": 0.1})
        self.assertIn("lot_size", errors)

    def test_volume_cannot_exceed_largest_allowed(self):
        _, errors = H.validate(dict(B.DEFAULTS), {"volume": 0.06})
        self.assertIn("volume", errors)
        merged, errors = H.validate(dict(B.DEFAULTS), {"volume": 0.06, "max_volume": 0.1})
        self.assertEqual(errors, {})
        self.assertAlmostEqual(merged["volume"], 0.06)

    def test_order_checks(self):
        good = {"side": "BUY", "volume": 0.01, "stop_distance": 10.0, "take_distance": 10.0}
        clean, errors = H.check_signal(good, 0.05)
        self.assertEqual(errors, {})
        self.assertEqual(clean["side"], B.SIDE_BUY)
        self.assertEqual((clean["stop_distance"], clean["take_distance"]), (10.0, 10.0))
        none = dict(good, stop_distance=0, take_distance=0)          # 0 means no stop and no take
        clean, errors = H.check_signal(none, 0.05)
        self.assertEqual(errors, {})
        self.assertEqual((clean["stop_distance"], clean["take_distance"]), (0.0, 0.0))
        tiny = dict(good, stop_distance=0.01)                       # no platform minimum: the broker decides
        clean, errors = H.check_signal(tiny, 0.05)
        self.assertEqual(errors, {})
        cases = [
            ("side", dict(good, side="hold")),
            ("volume", dict(good, volume=0.5)),
            ("stop_distance", dict(good, stop_distance=-1)),
            ("take_distance", dict(good, take_distance="abc")),
            ("stop_distance", dict(good, stop_distance=5000)),
            ("lot", dict(good, lot=0.1)),
        ]
        for name, body in cases:
            _, errors = H.check_signal(body, 0.05)
            self.assertIn(name, errors, f"{name} should be refused")
        _, errors = H.check_signal(good, 0.005)
        self.assertIn("volume", errors)
        _, errors = H.check_signal("not an object", 0.05)
        self.assertIn("body", errors)

    def test_rejected_change_stores_nothing(self):
        hub = H.Hub(temp_config())
        try:
            before = hub.bridge.read_params()[0]
            version, errors = hub.update({"volume": 9})
            self.assertIsNone(version)
            self.assertIn("volume", errors)
            self.assertEqual(hub.bridge.read_params()[0], before)
        finally:
            hub.bridge.close()


class PersistenceTests(unittest.TestCase):
    def test_accepted_change_survives_restart(self):
        cfg = temp_config()
        first = H.Hub(cfg)
        before = first.version
        version, _ = first.update({"volume": 0.03})
        self.assertEqual(version, before + 1)
        first.bridge.close()
        second = H.Hub(cfg)
        try:
            self.assertEqual(second.version, version)
            self.assertAlmostEqual(second.values["volume"], 0.03)
            self.assertAlmostEqual(second.bridge.read_params()[1]["volume"], 0.03)
        finally:
            second.bridge.close()

    def test_demo_is_marked_at_every_start(self):
        hub = H.Hub(temp_config())
        try:
            self.assertEqual((hub.values["run_demo"], hub.values["allow_demo"]), (1.0, 1.0))
            self.assertTrue(hub.status()["trading_on"])
        finally:
            hub.bridge.close()

    def test_a_real_mark_does_not_survive_a_restart(self):
        cfg = temp_config()
        first = H.Hub(cfg)
        first.update({"run_real": True})
        first.update({"allow_real": True})
        first.bridge.close()
        second = H.Hub(cfg)
        try:
            self.assertEqual((second.values["run_real"], second.values["allow_real"]), (0.0, 0.0))
            self.assertEqual((second.values["run_demo"], second.values["allow_demo"]), (1.0, 1.0))
            self.assertEqual(second.values["environment"], 1.0)
        finally:
            second.bridge.close()

    def test_bad_saved_file_falls_back_to_defaults(self):
        cfg = temp_config()
        with open(cfg["params_file"], "w", encoding="utf-8") as f:
            json.dump({"version": 5, "values": {"volume": 9}}, f)
        hub = H.Hub(cfg)
        try:
            self.assertEqual(hub.values["volume"], B.DEFAULTS["volume"])
        finally:
            hub.bridge.close()


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.hub = H.Hub(temp_config())
        self.server = start_server(self.hub)
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.hub.bridge.close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        head = {"Host": f"127.0.0.1:{self.port}"}
        head.update(headers or {})
        conn.request(method, path, body=body, headers=head)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        try:
            return resp.status, json.loads(raw or "{}")
        except ValueError:
            return resp.status, raw

    def post(self, path, payload, **headers):
        headers.setdefault("Content-Type", "application/json")
        return self.request("POST", path, json.dumps(payload), headers)

    def test_order_page_is_served(self):
        status, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("BUY", body)
        self.assertNotIn("Broker minimum", body)          # the page shows no platform minimum
        self.assertNotIn("Spread", body)

    def test_get_parameters(self):
        status, data = self.request("GET", "/api/parameters")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["version"], 1)     # the number moves with every start and change
        self.assertIn("volume", data["rules"])

    def test_valid_post_is_accepted(self):
        before = self.hub.version
        status, data = self.post("/api/parameters", {"values": {"volume": 0.02}})
        self.assertEqual(status, 200)
        self.assertEqual(data["version"], before + 1)

    def test_invalid_post_returns_reasons(self):
        status, data = self.post("/api/parameters", {"values": {"volume": 0.5}})
        self.assertEqual(status, 400)
        self.assertIn("volume", data["errors"])

    def test_the_switch_cannot_be_set_over_http(self):
        status, data = self.post("/api/parameters", {"values": {"trading_enabled": False}})
        self.assertEqual(status, 400)
        self.assertIn("trading_enabled", data["errors"])

    def test_a_trigger_can_be_set_over_http(self):
        status, data = self.post("/api/parameters", {"values": {"run_demo": True}})
        self.assertEqual(status, 200)
        self.assertEqual(data["values"]["run_demo"], 1.0)

    def test_cross_site_origin_refused(self):
        status, _ = self.post("/api/parameters", {"values": {"volume": 0.02}}, Origin="http://evil.example")
        self.assertEqual(status, 403)

    def test_form_post_refused(self):
        status, _ = self.request("POST", "/api/parameters", "values=1", {"Content-Type": "text/plain"})
        self.assertEqual(status, 415)

    def test_foreign_host_refused(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("GET", "/api/status", skip_host=True)
        conn.putheader("Host", "evil.example")
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()

    def test_arming_is_gone(self):
        status, _ = self.post("/api/arm", {"minutes": 5, "confirm": "ARM DEMO ORDERS"})
        self.assertEqual(status, 404)

    def test_signal_refused_while_nothing_is_marked(self):
        self.post("/api/parameters", {"values": {"run_demo": False}})
        status, data = self.post("/api/signal", {"side": "buy", "volume": 0.01,
                                                 "stop_distance": 10, "take_distance": 10})
        self.assertEqual(status, 409)
        self.assertIn("Nothing is marked", data["error"])

    def test_signal_accepted_then_refused_until_handled(self):
        arm(self.hub, "demo")                                # the page runs DEMO and ticks this account first
        body = {"side": "buy", "volume": 0.01, "stop_distance": 10, "take_distance": 10}
        status, data = self.post("/api/signal", body)
        self.assertEqual(status, 200)
        self.assertEqual(data["signal_id"], 1)
        status, data = self.post("/api/signal", body)        # the EA has not taken the first one yet
        self.assertEqual(status, 409)
        self.hub.bridge.acknowledge(1)
        status, _ = self.post("/api/signal", body)
        self.assertEqual(status, 200)

    def test_bad_signal_fields_return_reasons(self):
        status, data = self.post("/api/signal", {"side": "buy", "volume": 0.5,
                                                 "stop_distance": -5, "take_distance": 10})
        self.assertEqual(status, 400)
        self.assertIn("volume", data["errors"])
        self.assertIn("stop_distance", data["errors"])

    def test_confirmation_empty_before_the_ea_handles_an_order(self):
        status, data = self.request("GET", "/api/confirmation")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "none")


class MarketTests(unittest.TestCase):
    def test_price_row_is_read(self):
        path = os.path.join(tempfile.mkdtemp(), "market.csv")
        write_market(path, bid=4100.0, ask=4100.3)
        row = H.read_market(path)
        self.assertAlmostEqual(row["bid"], 4100.0)
        self.assertAlmostEqual(row["ask"], 4100.3)

    def test_unreadable_price_row_is_none(self):
        path = os.path.join(tempfile.mkdtemp(), "market.csv")
        with open(path, "w", encoding="ascii") as f:
            f.write("unix_utc,bid\r\n1,abc\r\n")
        self.assertIsNone(H.read_market(path))
        self.assertIsNone(H.read_market(os.path.join(tempfile.mkdtemp(), "missing.csv")))

    def test_small_distances_are_sent_not_blocked(self):
        hub = H.Hub(temp_config())
        arm(hub, "demo")
        try:
            code, _ = hub.send_signal({"side": "buy", "volume": 0.01, "stop_distance": 0.5, "take_distance": 0.5})
            self.assertEqual(code, 200)                       # the broker decides, not the hub
        finally:
            hub.bridge.close()

    def test_no_stop_and_no_take_is_accepted(self):
        hub = H.Hub(temp_config())
        arm(hub, "demo")
        try:
            code, payload = hub.send_signal({"side": "sell", "volume": 0.01, "stop_distance": 0, "take_distance": 0})
            self.assertEqual(code, 200)
            self.assertEqual((payload["stop_distance"], payload["take_distance"]), (0.0, 0.0))
        finally:
            hub.bridge.close()

    def test_orders_are_sent_without_a_price_row(self):
        hub = H.Hub(temp_config())
        try:
            hub.market_path = os.path.join(tempfile.mkdtemp(), "missing.csv")    # the price file is not there
            code, sent = hub.send_signal({"side": "buy", "volume": 0.01, "stop_distance": 10, "take_distance": 10})
            self.assertEqual(code, 200)
            hub.bridge.acknowledge(sent["signal_id"])
        finally:
            hub.bridge.close()

    def test_a_stale_price_row_does_not_stop_an_order(self):
        cfg = temp_config()
        write_market(cfg["market_file"], unix_utc=int(time.time()) - 60)
        hub = H.Hub(cfg)
        try:
            code, sent = hub.send_signal({"side": "buy", "volume": 0.01, "stop_distance": 10, "take_distance": 10})
            self.assertEqual(code, 200)
            self.assertFalse(hub.market_snapshot()["fresh"])
            hub.bridge.acknowledge(sent["signal_id"])
        finally:
            hub.bridge.close()

    def test_market_endpoint_has_bid_and_ask_and_no_minimum(self):
        hub = H.Hub(temp_config())
        server = start_server(hub)
        port = server.server_address[1]
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/market", headers={"Host": f"127.0.0.1:{port}"})
            data = json.loads(conn.getresponse().read().decode("utf-8"))
            conn.close()
            self.assertTrue(data["fresh"])
            self.assertAlmostEqual(data["bid"], 4100.0)
            self.assertAlmostEqual(data["ask"], 4100.3)
            self.assertNotIn("min_stop", data)
            self.assertNotIn("spread", data)
            self.assertNotIn("broker_minimum", data)
        finally:
            server.shutdown()
            server.server_close()
            hub.bridge.close()


@NEEDS_DLL
class BrokerAnswerTests(unittest.TestCase):
    def test_broker_refusal_and_mismatch_show_their_reasons(self):
        dll = ctypes.CDLL(str(DLL_PATH))
        dll.GB_PostResult.argtypes = [ctypes.c_int] * 4 + [ctypes.c_double] * 8
        self.assertEqual(dll.GB_Open(), 1)
        hub = H.Hub(temp_config())
        try:
            t0 = B.now_us()
            dll.GB_PostResult(5, 3, 0, 10016, 0.0, 0.0, 0.0, 0.01, t0, t0 + 10, t0 + 20, t0 + 30)
            out = hub.confirmation()
            self.assertEqual(out["status"], "broker_error")
            self.assertEqual(out["mt5_error_code"], 10016)
            self.assertIn("invalid stops", out["reason"])
            dll.GB_PostResult(6, 4, 777, 0, 4100.0, 4090.0, 0.0, 0.01, t0, t0 + 10, t0 + 20, t0 + 30)
            out = hub.confirmation()
            self.assertEqual(out["status"], "mismatch")
            self.assertIn("differs", out["reason"])
        finally:
            hub.bridge.close()
            dll.GB_Close()


@NEEDS_DLL
class ConfirmationTests(unittest.TestCase):
    def test_confirmation_shows_reason_and_timings(self):
        dll = ctypes.CDLL(str(DLL_PATH))
        dll.GB_PostResult.argtypes = [ctypes.c_int] * 4 + [ctypes.c_double] * 8
        self.assertEqual(dll.GB_Open(), 1)
        hub = H.Hub(temp_config())
        try:
            t0 = B.now_us()
            dll.GB_PostResult(3, 2, 0, 6, 0.0, 0.0, 0.0, 0.01, t0, t0 + 50, 0.0, t0 + 60)
            out = hub.confirmation()
            self.assertEqual(out["status"], "refused")
            self.assertEqual(out["signal_id"], 3)
            self.assertEqual(out["reason"], "max open trades reached")
            self.assertEqual(out["latency"]["written_to_read_us"], 50)
            self.assertEqual(out["latency"]["written_to_confirmed_us"], 60)

            dll.GB_PostResult(4, 1, 99001, 0, 4100.25, 4090.0, 4110.0, 0.01, t0, t0 + 10, t0 + 20, t0 + 150000)
            out = hub.confirmation()
            self.assertEqual(out["status"], "placed")
            self.assertEqual(out["ticket"], 99001)
            self.assertEqual(out["fill_price"], 4100.25)
            self.assertEqual(out["latency"]["sent_to_confirmed_us"], 149980)
        finally:
            hub.bridge.close()
            dll.GB_Close()


@NEEDS_DLL
class RoundTripTests(unittest.TestCase):
    """The path without MT5: the page's request to the hub, the DLL acting as the EA, the result, and back."""

    def test_order_round_trip(self):
        dll = ctypes.CDLL(str(DLL_PATH))
        dp = ctypes.POINTER(ctypes.c_double)
        ip = ctypes.POINTER(ctypes.c_int)
        dll.GB_ReadSignal.argtypes = [ip, ip, dp, dp, dp, ip, dp]
        dll.GB_PostResult.argtypes = [ctypes.c_int] * 4 + [ctypes.c_double] * 8
        dll.GB_NowUs.restype = ctypes.c_double
        self.assertEqual(dll.GB_Open(), 1)
        hub = H.Hub(temp_config())
        arm(hub, "demo")
        server = start_server(hub)
        port = server.server_address[1]

        def call(method, path, body=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            head = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"}
            conn.request(method, path, body, head)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8") or "{}")
            conn.close()
            return resp.status, data

        try:
            status, sent = call("POST", "/api/signal",
                                json.dumps({"side": "sell", "volume": 0.01,
                                            "stop_distance": 10, "take_distance": 10}))
            self.assertEqual(status, 200)
            sid, side, created = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
            vol, stop_d, take_d, written = ctypes.c_double(), ctypes.c_double(), ctypes.c_double(), ctypes.c_double()
            new = dll.GB_ReadSignal(ctypes.byref(sid), ctypes.byref(side), ctypes.byref(vol),
                                    ctypes.byref(stop_d), ctypes.byref(take_d), ctypes.byref(created),
                                    ctypes.byref(written))
            self.assertEqual((new, sid.value, side.value), (1, sent["signal_id"], 2))
            self.assertEqual((stop_d.value, take_d.value), (10.0, 10.0))
            read_us = dll.GB_NowUs()
            sent_us = dll.GB_NowUs()
            # What the EA does after OrderSend: post the broker's answer, then acknowledge.
            dll.GB_PostResult(sid.value, 1, 55555, 0, 4100.0, 4110.0, 4090.0, vol.value,
                              written.value, read_us, sent_us, dll.GB_NowUs())
            dll.GB_Ack(sid.value)
            status, out = call("GET", "/api/confirmation")
            self.assertEqual(status, 200)
            self.assertEqual(out["status"], "placed")
            self.assertEqual(out["signal_id"], sent["signal_id"])
            self.assertEqual(out["ticket"], 55555)
            self.assertEqual((out["stop_loss"], out["take_profit"]), (4110.0, 4090.0))
            self.assertFalse(hub.bridge.status()["signal_pending"])
        finally:
            server.shutdown()
            server.server_close()
            hub.bridge.close()
            dll.GB_Close()


@NEEDS_DLL
class HeartbeatStatusTests(unittest.TestCase):
    def test_connected_after_heartbeat_changes(self):
        dll = ctypes.CDLL(str(DLL_PATH))
        self.assertEqual(dll.GB_Open(), 1)
        hub = H.Hub(temp_config(heartbeat_timeout_seconds=10))
        try:
            hub.watch_heartbeat()
            self.assertFalse(hub.status()["bridge"]["connected"])
            dll.GB_Heartbeat()
            hub.watch_heartbeat()
            self.assertTrue(hub.status()["bridge"]["connected"])
        finally:
            hub.bridge.close()
            dll.GB_Close()


class CloseAndTradesTests(unittest.TestCase):
    """Closing an order from the page, and the open and closed order tables."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.trades = os.path.join(self.folder, "trades.csv")
        cfg = temp_config(trades_file=self.trades, trades_max_age_seconds=3600, market_max_age_seconds=3600)
        self.hub = H.Hub(cfg)
        self.server = start_server(self.hub)
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.hub.bridge.close()

    def call(self, method, path, payload=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        head = {"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"}
        conn.request(method, path, None if payload is None else json.dumps(payload), head)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw or "{}")

    def write_trades(self, rows):
        with open(self.trades, "w", encoding="ascii", newline="") as f:
            f.write("state,ticket,side,lots,open_time,open_price,stop_loss,take_profit,"
                    "close_time,close_price,profit,comment\r\n")
            for row in rows:
                f.write(row + "\r\n")

    def test_close_is_a_signal_with_volume_zero_and_the_ticket_in_the_stop_field(self):
        status, data = self.call("POST", "/api/close", {"ticket": 12345})
        self.assertEqual(status, 200)
        self.assertEqual(data["close_ticket"], 12345)
        sig = self.hub.bridge.read_signal()
        self.assertEqual(sig["id"], data["signal_id"])
        self.assertEqual(sig["volume"], 0.0)
        self.assertEqual((sig["sl"], sig["tp"]), (12345.0, 0.0))

    def test_close_works_while_nothing_runs_and_while_an_account_type_runs(self):
        status, _ = self.call("POST", "/api/close", {"ticket": 12345})
        self.assertEqual(status, 200)
        self.hub.bridge.acknowledge(self.hub.bridge.read_signal()["id"])
        arm(self.hub, "demo")
        status, _ = self.call("POST", "/api/close", {"ticket": 12346})
        self.assertEqual(status, 200)

    def test_bad_tickets_are_refused(self):
        for bad in (0, -5, "12", True, 1.5, None):
            status, data = self.call("POST", "/api/close", {"ticket": bad})
            self.assertEqual(status, 400, f"ticket {bad!r} should be refused")
            self.assertIn("ticket", data["errors"])
        status, _ = self.call("POST", "/api/close", {})
        self.assertEqual(status, 400)
        self.assertFalse(self.hub.bridge.status()["signal_pending"])

    def test_close_is_sent_without_a_price_row(self):
        self.hub.market_path = os.path.join(self.folder, "missing.csv")
        status, data = self.call("POST", "/api/close", {"ticket": 12345})
        self.assertEqual(status, 200)
        self.hub.bridge.acknowledge(data["signal_id"])

    def test_second_close_waits_until_the_first_is_handled(self):
        status, first = self.call("POST", "/api/close", {"ticket": 12345})
        self.assertEqual(status, 200)
        status, _ = self.call("POST", "/api/close", {"ticket": 12346})
        self.assertEqual(status, 409)
        self.hub.bridge.acknowledge(first["signal_id"])
        status, _ = self.call("POST", "/api/close", {"ticket": 12346})
        self.assertEqual(status, 200)

    def test_trades_are_split_into_open_and_closed(self):
        self.write_trades([
            "OPEN,111,buy,0.01,1795789800,4100.00000,4090.00000,4110.00000,0,0.00000,-1.50,sig5",
            "CLOSED,110,sell,0.02,1795789000,4120.00000,0.00000,4100.00000,1795789700,4105.00000,19.00,sig4",
        ])
        status, data = self.call("GET", "/api/trades")
        self.assertEqual(status, 200)
        self.assertTrue(data["fresh"])
        self.assertEqual(data["time_zone"], "MT5 server time")
        self.assertEqual([t["ticket"] for t in data["open"]], [111])
        self.assertEqual([t["ticket"] for t in data["closed"]], [110])
        opened = data["open"][0]
        self.assertEqual(opened["side"], "buy")
        self.assertEqual(opened["open_time"], "2026-11-27 14:30:00")
        self.assertEqual((opened["stop_loss"], opened["take_profit"]), (4090.0, 4110.0))
        self.assertIsNone(opened["close_time"])
        self.assertIsNone(opened["close_price"])
        self.assertEqual(opened["profit"], -1.5)
        closed = data["closed"][0]
        self.assertEqual(closed["close_time"], "2026-11-27 14:28:20")
        self.assertEqual(len(closed["close_time"]), 19)
        self.assertIsNone(closed["stop_loss"])          # zero means no stop
        self.assertEqual(closed["close_price"], 4105.0)
        self.assertEqual(closed["profit"], 19.0)
        self.assertEqual(closed["comment"], "sig4")

    def test_missing_trade_file_is_not_fresh(self):
        status, data = self.call("GET", "/api/trades")
        self.assertEqual(status, 200)
        self.assertFalse(data["fresh"])
        self.assertEqual((data["open"], data["closed"]), ([], []))

    def test_old_trade_file_is_not_fresh(self):
        self.write_trades(["OPEN,111,buy,0.01,1795789800,4100.00000,0.00000,0.00000,0,0.00000,0.00,sig5"])
        old = time.time() - 7200
        os.utime(self.trades, (old, old))
        status, data = self.call("GET", "/api/trades")
        self.assertEqual(status, 200)
        self.assertFalse(data["fresh"])
        self.assertEqual([t["ticket"] for t in data["open"]], [111])

    def test_order_page_has_open_and_closed_tables(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/", headers={"Host": f"127.0.0.1:{self.port}"})
        body = conn.getresponse().read().decode("utf-8")
        conn.close()
        self.assertIn("Open orders", body)
        self.assertIn("Closed orders", body)
        self.assertIn("MT5 server time", body)


@NEEDS_DLL
class CloseAnswerTests(unittest.TestCase):
    """The EA's answer to a close, as the page shows it."""

    def test_closed_and_not_open_answers(self):
        dll = ctypes.CDLL(str(DLL_PATH))
        dll.GB_PostResult.argtypes = [ctypes.c_int] * 4 + [ctypes.c_double] * 8
        self.assertEqual(dll.GB_Open(), 1)
        hub = H.Hub(temp_config())
        try:
            t0 = B.now_us()
            dll.GB_PostResult(8, 5, 12345, 0, 4105.0, 0.0, 0.0, 0.01, t0, t0 + 10, t0 + 20, t0 + 30)
            out = hub.confirmation()
            self.assertEqual(out["status"], "closed")
            self.assertEqual(out["ticket"], 12345)
            self.assertEqual(out["fill_price"], 4105.0)
            self.assertNotIn("reason", out)
            dll.GB_PostResult(9, 2, 12346, 14, 0.0, 0.0, 0.0, 0.0, t0, t0 + 10, 0.0, t0 + 30)
            out = hub.confirmation()
            self.assertEqual(out["status"], "refused")
            self.assertEqual(out["ticket"], 12346)
            self.assertIn("not open", out["reason"])
        finally:
            hub.bridge.close()
            dll.GB_Close()


BARS_HEADER = "bar_time,open,high,low,close\r\n"
TRADES_HEADER = ("state,ticket,side,lots,open_time,open_price,stop_loss,take_profit,"
                 "close_time,close_price,profit,comment\r\n")


def write_text(path, text):
    with open(path, "w", encoding="ascii", newline="") as f:
        f.write(text)


def write_live_market(path, now=None, bid=4100.0, ask=4100.3, offset=10800, period=5,
                      version=H.EXPECTED_EA_VERSION, demo=1, account=0, ea_trading=1):
    """A price row in the format the current GoldOrderEA writes."""
    stamp = int(time.time()) if now is None else now
    with open(path, "w", encoding="ascii", newline="") as f:
        f.write("unix_utc,symbol,bid,ask,last_tick_age_s,demo,account_currency,server_time,server_offset_s,"
                "period_min,ea_version,ea_started,account,ea_trading\r\n")
        f.write(f"{stamp},XAUUSDm,{bid:.5f},{ask:.5f},0.4,{demo},USD,{stamp + offset},{offset},{period},"
                f"{version},{stamp - 600},{account},{ea_trading}\r\n")


class LiveFileTests(unittest.TestCase):
    """Reading the files GoldOrderEA writes, the way the hub reads them while the EA is writing."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()

    def path(self, name):
        return os.path.join(self.folder, name)

    def test_empty_file_keeps_the_last_good_reading(self):
        path = self.path("bars.csv")
        write_text(path, BARS_HEADER + "100,1,2,0.5,1.5\r\n")
        live = H.LiveFile(path, H.parse_bars)
        self.assertEqual(len(live.read()[0]), 1)
        write_text(path, "")                                   # caught while the EA is writing it
        later = time.time() + 1
        os.utime(path, (later, later))
        data, _ = live.read()
        self.assertEqual(len(data), 1)

    def test_partial_last_line_is_left_out(self):
        path = self.path("bars.csv")
        write_text(path, BARS_HEADER + "100,1,2,0.5,1.5\r\n200,1,2,0.5")
        data, _ = H.LiveFile(path, H.parse_bars).read()
        self.assertEqual([bar["time"] for bar in data], [100])

    def test_header_only_is_an_empty_list(self):
        path = self.path("bars.csv")
        write_text(path, BARS_HEADER)
        data, age = H.LiveFile(path, H.parse_bars).read()
        self.assertEqual(data, [])
        self.assertIsNotNone(age)

    def test_missing_file_has_no_data_and_no_age(self):
        data, age = H.LiveFile(self.path("none.csv"), H.parse_bars).read()
        self.assertIsNone(data)
        self.assertIsNone(age)

    def test_changed_file_is_read_again(self):
        path = self.path("trades.csv")
        write_text(path, TRADES_HEADER + "OPEN,111,buy,0.01,1795789800,4100.00000,0.00000,0.00000,0,0.00000,1.00,sig5\r\n")
        live = H.LiveFile(path, H.parse_trades)
        self.assertAlmostEqual(live.read()[0][0][0]["profit"], 1.0)
        write_text(path, TRADES_HEADER + "OPEN,111,buy,0.01,1795789800,4100.00000,0.00000,0.00000,0,0.00000,7.50,sig5\r\n")
        later = time.time() + 2
        os.utime(path, (later, later))
        self.assertAlmostEqual(live.read()[0][0][0]["profit"], 7.5)

    def test_parse_market_reads_clocks_and_version(self):
        now = 1795789800
        row = H.parse_market("unix_utc,symbol,bid,ask,last_tick_age_s,demo,account_currency,server_time,"
                             "server_offset_s,period_min,ea_version,ea_started\r\n"
                             f"{now},XAUUSDm,4100.00000,4100.30000,0.4,1,USD,{now + 10800},10800,5,3,{now - 600}\r\n")
        self.assertEqual(row["server_offset_s"], 10800.0)
        self.assertEqual(row["period_min"], 5.0)
        self.assertEqual(row["ea_version"], 3.0)

    def test_old_price_row_without_clocks_still_reads(self):
        row = H.parse_market("unix_utc,symbol,bid,ask,last_tick_age_s,demo,account_currency\r\n"
                             "1795789800,XAUUSDm,4100.0,4100.3,0.4,1,USD\r\n")
        self.assertEqual(row["ea_version"], 0.0)
        self.assertEqual(row["bid"], 4100.0)

    def test_parse_trades_gives_times_as_text_and_seconds(self):
        open_rows, closed_rows = H.parse_trades(
            TRADES_HEADER + "CLOSED,110,sell,0.02,1795789000,4120.00000,0.00000,4100.00000,"
                            "1795789700,4105.00000,19.00,sig4\r\n")
        self.assertEqual(open_rows, [])
        self.assertEqual(closed_rows[0]["close_at"], 1795789700)
        self.assertEqual(closed_rows[0]["close_time"], "2026-11-27 14:28:20")
        self.assertIsNone(closed_rows[0]["stop_loss"])

    def test_offset_and_clock_text(self):
        self.assertEqual(H.utc_offset_text(10800), "UTC+3")
        self.assertEqual(H.utc_offset_text(-18000), "UTC-5")
        self.assertEqual(H.utc_offset_text(19800), "UTC+5:30")
        self.assertEqual(H.clock_text(1795789800), "14:30:00")


class OrderPermissionTests(unittest.TestCase):
    """The person marks the account type: its toggle and its checkbox both on. Orders go to the marked environment.
    The hub does not check which account MT5 is logged into. Turning on one account type turns the other off.
    Closing never needs a mark."""

    def setUp(self):
        folder = tempfile.mkdtemp()
        self.market = os.path.join(folder, "market.csv")
        self.trades = os.path.join(folder, "trades.csv")
        write_text(self.trades, TRADES_HEADER +
                   "OPEN,111,buy,0.01,1795789800,4100.00000,4090.00000,4110.00000,0,0.00000,-1.50,sig5\r\n")
        self.hub = H.Hub(temp_config(market_file=self.market, trades_file=self.trades, trades_max_age_seconds=3600))
        self.hub.bridge.acknowledge(self.hub.bridge.read_signal()["id"])   # nothing left waiting from earlier tests
        self.clock = time.time()
        self.set_account(demo=1, account=5555)

    def tearDown(self):
        self.hub.bridge.close()

    def touch(self):
        """Gives the price file a new modification time, so the hub reads it again at once."""
        self.clock += 1
        os.utime(self.market, (self.clock, self.clock))

    def set_account(self, demo, account, ea_trading=1, now=None):
        """Writes the price row GoldOrderEA writes. The hub does not judge it; it only shows it on the page."""
        write_live_market(self.market, now=now, demo=demo, account=account, ea_trading=ea_trading)
        self.touch()

    def set_values(self, values):
        """Changes parameters the way the order page does, and fails the test if the hub refuses them."""
        version, result = self.hub.update(values)
        self.assertIsNotNone(version, result)

    def refused(self, values):
        """The hub refuses this change and stores nothing. Returns its reasons."""
        before = dict(self.hub.values)
        version, errors = self.hub.update(values)
        self.assertIsNone(version)
        self.assertEqual(self.hub.values, before)
        return errors

    def order(self):
        return self.hub.send_signal({"side": "buy", "volume": 0.01, "stop_distance": 10, "take_distance": 10})

    def sent_order(self):
        """Sends an order, expects it to go, and acknowledges it so the next test starts clean."""
        code, sent = self.order()
        self.assertEqual(code, 200)
        self.hub.bridge.acknowledge(sent["signal_id"])

    def order_refusal(self):
        """The reason the hub gives for refusing an order now."""
        code, payload = self.order()
        self.assertEqual(code, 409)
        return payload["error"]

    def test_every_start_marks_demo_and_never_real(self):
        cfg = temp_config(market_file=self.market)
        params = os.path.join(tempfile.mkdtemp(), "params.json")
        saved = dict(B.DEFAULTS, trading_enabled=0.0, environment=2.0, run_real=1.0, allow_real=1.0)
        with open(params, "w", encoding="utf-8") as f:
            json.dump({"version": 7, "values": saved}, f)
        cfg["params_file"] = params
        hub = H.Hub(cfg)
        try:
            self.assertEqual((hub.values["run_demo"], hub.values["allow_demo"]), (1.0, 1.0))
            self.assertEqual((hub.values["run_real"], hub.values["allow_real"]), (0.0, 0.0))
            self.assertEqual((hub.values["environment"], hub.values["trading_enabled"]), (1.0, 1.0))
            self.assertEqual(hub.bridge.read_params()[1]["environment"], 1.0)
        finally:
            hub.bridge.close()

    def test_demo_marked_at_start_sends_orders(self):
        self.sent_order()

    def test_switching_the_demo_toggle_off_stops_orders(self):
        self.set_values({"run_demo": False})
        self.assertIn("Nothing is marked", self.order_refusal())
        self.set_values({"run_demo": True})
        self.sent_order()

    def test_a_checkbox_alone_marks_nothing(self):
        self.set_values({"run_demo": False})
        self.set_values({"allow_demo": True})
        self.assertIn("Nothing is marked", self.order_refusal())

    def test_real_is_marked_by_its_toggle_and_its_checkbox(self):
        self.set_values({"run_real": True})                   # turns DEMO off
        self.assertEqual((self.hub.values["run_demo"], self.hub.values["allow_demo"]), (0.0, 0.0))
        self.assertIn("Nothing is marked", self.order_refusal())
        self.set_values({"allow_real": True})
        self.assertEqual(self.hub.values["environment"], 2.0)
        self.sent_order()

    def test_the_real_checkbox_can_be_ticked_while_mt4_is_on_demo(self):
        self.set_values({"allow_real": True})                 # MT5 is on DEMO: the checkbox is still available
        self.assertEqual((self.hub.values["allow_real"], self.hub.values["run_demo"], self.hub.values["allow_demo"]),
                         (1.0, 0.0, 0.0))

    def test_orders_do_not_depend_on_the_account_mt4_is_logged_into(self):
        self.set_account(demo=0, account=7777)               # MT5 now shows a REAL account; the DEMO mark stays
        self.sent_order()
        self.set_account(demo=1, account=0)                  # MT5 reports no account at all
        self.sent_order()

    def test_orders_do_not_depend_on_the_price_row_or_the_trading_input(self):
        self.set_account(demo=1, account=5555, ea_trading=0)
        self.sent_order()
        os.remove(self.market)
        self.hub.bridge.acknowledge(self.hub.bridge.read_signal()["id"])
        self.sent_order()

    def test_nothing_marked_refuses_orders_and_closing_still_works(self):
        self.set_values({"run_demo": False})
        self.assertIn("Nothing is marked", self.order_refusal())
        self.assertEqual(self.hub.close_order({"ticket": 111})[0], 200)

    def test_closing_needs_no_mark(self):
        self.set_values({"run_demo": False})
        code, _ = self.hub.close_order({"ticket": 111})
        self.assertEqual(code, 200)

    def test_one_account_type_per_request(self):
        self.assertIn("triggers", self.refused({"run_demo": True, "run_real": True}))
        self.assertIn("triggers", self.refused({"run_demo": True, "allow_real": True}))

    def test_the_triggers_take_only_true_or_false(self):
        for name in H.TRIGGERS:
            for bad in ("yes", 2, 0.5, None):
                with self.subTest(name=name, bad=bad):
                    self.assertIn(name, self.refused({name: bad}))
            merged, errors = H.validate(dict(B.DEFAULTS), {name: True})
            self.assertEqual(errors, {})
            self.assertEqual(merged[name], 1.0)

    def test_the_switch_and_the_account_are_not_set_from_outside(self):
        for name in ("trading_enabled", "environment", "order_account"):
            with self.subTest(name=name):
                self.assertIn(name, self.refused({name: 1}))

    def test_the_market_row_gives_the_account_number_and_the_type(self):
        self.set_account(demo=0, account=5555)
        with open(self.market, encoding="ascii") as f:
            row = H.parse_market(f.read())
        self.assertEqual(row["account"], 5555.0)
        self.assertEqual(row["demo"], 0.0)
        self.assertEqual(row["ea_trading"], 1.0)

    def test_the_order_page_has_the_marks_and_no_check_card(self):
        html = (HERE / "index.html").read_text(encoding="utf-8")
        for text in ('id="run-demo"', 'id="run-real"', 'id="allow-demo"', 'id="allow-real"', 'id="account"',
                     "I confirm this is the DEMO account", "I confirm this is the REAL account"):
            self.assertIn(text, html)
        for text in ('id="v-result"', "Before an order", "Ticked for this account"):
            self.assertNotIn(text, html)


class EaRulesTests(unittest.TestCase):
    """GoldOrderEA judges nothing about the account. The person marks the account type, and the hub sends what the
    person marked."""

    def setUp(self):
        self.source = "".join((HERE / name).read_text(encoding="utf-8")
                              for name in ("GoldOrderEA.mq5", "GoldOrderTrade.mqh", "GoldOrderFiles.mqh"))

    def test_the_ea_has_no_account_mode_input_and_no_account_checks(self):
        for text in ("InpAccountMode", "declaredMode", "RF_MODE_MISMATCH", "RF_ACCOUNT_MODE", "RF_NOT_TICKED"):
            self.assertNotIn(text, self.source, text)

    def test_checksignal_does_not_look_at_the_account(self):
        body = self.source[self.source.index("int CheckSignal("):]
        body = body[:body.index("\n}\n")]
        for name in ("IsDemo", "AccountNumber", "p[6]", "p[7]"):
            self.assertNotIn(name, body, name)

    def test_the_ea_is_version_seven_like_the_hub_expects(self):
        self.assertIn("#define EA_VERSION 7", self.source)
        self.assertEqual(H.EXPECTED_EA_VERSION, 7)

    def test_every_refusal_the_ea_can_send_has_a_reason_on_the_page(self):
        codes = {int(code) for code in re.findall(r"#define RF_\w+\s+(\d+)", self.source)}
        self.assertEqual(codes - set(B.REFUSAL_REASONS), set())


class LiveViewTests(unittest.TestCase):
    """The snapshot the order page reads, and the checks the hub presents from it."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.market = os.path.join(self.folder, "market.csv")
        self.trades = os.path.join(self.folder, "trades.csv")
        self.bars = os.path.join(self.folder, "bars.csv")
        write_live_market(self.market)
        write_text(self.trades, TRADES_HEADER +
                   "OPEN,111,buy,0.01,1795789800,4100.00000,4090.00000,4110.00000,0,0.00000,-1.50,sig5\r\n")
        write_text(self.bars, BARS_HEADER + "1795789500,4099.0,4101.0,4098.5,4100.0\r\n"
                   "1795789800,4100.0,4102.0,4099.5,4101.5\r\n" "1795789860,4101.5,4101.9,4100.8,4101.0\r\n")
        self.hub = H.Hub(temp_config(market_file=self.market, trades_file=self.trades, bars_file=self.bars,
                                     trades_max_age_seconds=3600, bars_max_age_seconds=3600))

    def tearDown(self):
        self.hub.bridge.close()

    def check(self, live, name):
        return next(c for c in live["checks"] if c["name"] == name)

    def test_checks_are_ok_when_the_ea_is_current_and_writing(self):
        self.hub.heartbeat_changed_at = time.monotonic()
        live = self.hub.live()
        for name in ("MT5 EA connected", "GoldOrderEA version", "Price from MT5",
                     "Trade list from MT5", "Chart candles"):
            self.assertEqual(self.check(live, name)["state"], "ok", name)
        self.assertEqual(live["period"], "M5")
        self.assertEqual(live["symbol"], "XAUUSDm")
        self.assertEqual(live["server_offset_seconds"], 10800)
        self.assertEqual([bar["time"] for bar in live["bars"]["items"]], [1795789500, 1795789800, 1795789860])
        self.assertEqual(live["trades"]["open"][0]["ticket"], 111)
        self.assertIn("UTC+3", self.check(live, "MT5 clock")["text"])

    def test_no_heartbeat_is_a_problem_with_the_fix(self):
        check = self.check(self.hub.live(), "MT5 EA connected")
        self.assertEqual(check["state"], "problem")
        self.assertIn("attach GoldOrderEA", check["text"])

    def test_old_ea_is_reported_with_the_fix(self):
        write_live_market(self.market, version=2)
        later = time.time() + 1
        os.utime(self.market, (later, later))
        check = self.check(self.hub.live(), "GoldOrderEA version")
        self.assertEqual(check["state"], "problem")
        self.assertIn("remove it from the chart and attach it again", check["text"])

    def test_missing_files_are_problems_not_errors(self):
        os.remove(self.trades)
        os.remove(self.bars)
        live = self.hub.live()
        self.assertEqual(self.check(live, "Trade list from MT5")["state"], "problem")
        self.assertIn("no trades.csv", self.check(live, "Trade list from MT5")["text"])
        self.assertEqual(self.check(live, "Chart candles")["state"], "problem")
        self.assertEqual(live["bars"]["items"], [])

    def test_stale_candles_are_a_problem(self):
        old = time.time() - 7200
        os.utime(self.bars, (old, old))
        check = self.check(self.hub.live(), "Chart candles")
        self.assertEqual(check["state"], "problem")
        self.assertIn("candles are", check["text"])

    def test_waiting_order_is_shown_until_the_ea_answers(self):
        self.hub.bridge.publish_signal(B.SIDE_BUY, 0.01, 10.0, 10.0)
        live = self.hub.live()
        self.assertEqual(live["waiting"]["signal_id"], 1)
        self.assertEqual(self.check(live, "Order waiting for MT5")["state"], "wait")
        self.hub.bridge.acknowledge(1)
        live = self.hub.live()
        self.assertIsNone(live["waiting"])
        self.assertEqual(self.check(live, "Order waiting for MT5")["state"], "ok")

    def test_the_view_shows_that_demo_is_marked_at_start(self):
        live = self.hub.live()
        self.assertTrue(live["trading_on"])
        self.assertNotIn("validation", live)

    def test_live_endpoint_and_page_are_served(self):
        self.hub.heartbeat_changed_at = time.monotonic()
        server = start_server(self.hub)
        port = server.server_address[1]
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/live", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(len(data["bars"]["items"]), 3)
            self.assertIn("checks", data)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})
            page = conn.getresponse().read().decode("utf-8")
            conn.close()
            self.assertIn('id="open-body"', page)
            self.assertIn('id="closed-body"', page)
            self.assertIn("/api/trades", page)
            self.assertIn('id="placed-body"', page)
            self.assertIn('id="close-all"', page)
            self.assertNotIn("'Confirm'", page)
        finally:
            server.shutdown()
            server.server_close()


class PlacedOrdersTests(unittest.TestCase):
    """The orders sent from this page, read from GoldOrderEA's result rows (orders_results.csv)."""

    HEADER = "time_utc,signal_id,status,ticket,code,price,stop_loss,take_profit,volume\r\n"

    def test_placed_rows_give_side_and_newest_first(self):
        text = self.HEADER + (
            "1796007656,1,1,213315599,0,3663.65600,3653.99700,3673.99700,0.01\r\n"
            "1796004650,2,2,0,5,0.00000,10.00000,10.00000,0.01\r\n"
            "1796020475,4,1,213339235,0,3655.92300,3646.34900,3666.34900,0.01\r\n"
            "1796021217,5,1,213340318,0,3659.10700,3649.19900,3669.19900,0.01\r\n"
            "1796000000,6,1,213340400,0,3650.00000,3660.00000,3640.00000,0.01\r\n"
        )
        items = H.parse_placed(text)
        self.assertEqual([i["ticket"] for i in items], [213340318, 213339235, 213315599, 213340400])
        self.assertEqual([i["side"] for i in items], ["buy", "buy", "buy", "sell"])
        self.assertEqual({i["result"] for i in items}, {"placed"})
        self.assertEqual(items[0]["lots"], 0.01)
        self.assertEqual(items[0]["open_price"], 3659.107)
        self.assertEqual(items[0]["stop_loss"], 3649.199)

    def test_a_close_from_this_page_is_shown(self):
        text = self.HEADER + (
            "1796020475,4,1,213339235,0,3655.92300,3646.34900,3666.34900,0.01\r\n"
            "1796020900,5,5,213339235,0,3659.10000,0.00000,0.00000,0.01\r\n"
        )
        items = H.parse_placed(text)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["result"], "closed here")
        self.assertEqual(items[0]["close_price"], 3659.1)

    def test_partial_last_line_is_left_out(self):
        text = self.HEADER + (
            "1796020475,4,1,213339235,0,3655.92300,3646.34900,3666.34900,0.01\r\n"
            "1796021217,5,1,2133"
        )
        self.assertEqual([i["ticket"] for i in H.parse_placed(text)], [213339235])

    def test_hub_lists_placed_orders_and_none_without_the_file(self):
        folder = tempfile.mkdtemp()
        results = os.path.join(folder, "orders_results.csv")
        write_text(results, self.HEADER + "1796020475,4,1,213339235,0,3655.92300,3646.34900,3666.34900,0.01\r\n")
        hub = H.Hub(temp_config(results_file=results))
        self.assertEqual([i["ticket"] for i in hub.trades_snapshot()["placed"]], [213339235])
        hub.results_path = os.path.join(folder, "missing.csv")
        self.assertEqual(hub.trades_snapshot()["placed"], [])

    def test_the_list_from_mt4_gives_each_placed_order_its_state(self):
        folder = tempfile.mkdtemp()
        results = os.path.join(folder, "orders_results.csv")
        trades = os.path.join(folder, "trades.csv")
        write_text(results, self.HEADER
                   + "1796020475,4,1,213339235,0,3655.92300,3646.34900,3666.34900,0.01\r\n"
                   + "1796021217,5,1,213340318,0,3659.10700,3649.19900,3669.19900,0.01\r\n"
                   + "1796022293,6,1,213341772,0,3658.91300,3648.99300,3668.99300,0.01\r\n")
        write_text(trades,
                   "state,ticket,side,lots,open_time,open_price,stop_loss,take_profit,close_time,close_price,"
                   "profit,comment\r\n"
                   "OPEN,213341772,buy,0.01,1796022296,3658.91300,3648.99300,3668.99300,0,0.00000,2.10,sig6\r\n"
                   "CLOSED,213339235,buy,0.01,1796020478,3655.92300,3646.34900,3666.34900,1796021260,"
                   "3659.70600,3.79,sig4\r\n")
        hub = H.Hub(temp_config(results_file=results, trades_file=trades, trades_max_age_seconds=3600))
        placed = {item["ticket"]: item for item in hub.trades_snapshot()["placed"]}
        self.assertEqual(placed[213341772]["result"], "open")
        self.assertEqual(placed[213339235]["result"], "closed")
        self.assertEqual(placed[213339235]["close_price"], 3659.706)
        self.assertEqual(placed[213340318]["result"], "placed")


class FakeEA:
    """Stands in for GoldOrderEA on the bridge: answers each close at once, or never answers."""

    def __init__(self, answer=True):
        self.answer = answer
        self.pending = False
        self.result = None
        self.next_id = 1
        self.closed_tickets = []

    def status(self):
        return {"signal_pending": self.pending}

    def publish_signal(self, side, volume, sl=0.0, tp=0.0):
        signal_id = self.next_id
        self.next_id += 1
        self.closed_tickets.append(int(sl))
        if self.answer:
            self.result = {"id": signal_id, "status": "closed", "status_code": 5, "ticket": int(sl), "code": 0,
                           "price": 3660.0, "sl": 0.0, "tp": 0.0, "volume": 0.01, "written_us": 0.0,
                           "read_us": 0.0, "sent_us": 0.0, "confirmed_us": 0.0, "when": int(time.time())}
        else:
            self.pending = True
        return signal_id

    def read_result(self):
        return self.result


TRADES_TWO_OPEN = (
    "state,ticket,side,lots,open_time,open_price,stop_loss,take_profit,close_time,close_price,profit,comment\r\n"
    "OPEN,110,buy,0.01,1796007656,3663.65600,3653.99700,3673.99700,0,0.00000,2.10,\r\n"
    "OPEN,111,sell,0.01,1796020475,3655.92300,3665.00000,3645.00000,0,0.00000,-1.00,\r\n"
)


class CloseAllTests(unittest.TestCase):
    """Closing the open orders on the page's list: one close at a time, each waiting for the EA's answer."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.trades = os.path.join(self.folder, "trades.csv")
        write_text(self.trades, TRADES_TWO_OPEN)
        self.hub = H.Hub(temp_config(trades_file=self.trades, trades_max_age_seconds=3600,
                                     market_max_age_seconds=3600))
        self.ea = FakeEA()
        self.hub.bridge = self.ea
        self.saved_wait = H.CLOSE_ALL_WAIT
        H.CLOSE_ALL_WAIT = 0.5

    def tearDown(self):
        H.CLOSE_ALL_WAIT = self.saved_wait

    def wait_until_done(self):
        deadline = time.monotonic() + 10
        while self.hub.closing_snapshot()["running"] and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.hub.closing_snapshot()

    def test_each_open_order_is_closed_in_turn(self):
        status, payload = self.hub.close_all()
        self.assertEqual(status, 200)
        self.assertEqual(payload["tickets"], [110, 111])
        done = self.wait_until_done()
        self.assertEqual([r["status"] for r in done["results"]], ["closed", "closed"])
        self.assertEqual(self.ea.closed_tickets, [110, 111])
        self.assertEqual((done["total"], done["done"]), (2, 2))

    def test_nothing_is_sent_without_a_list(self):
        os.remove(self.trades)
        self.assertEqual(self.hub.close_all()[0], 409)
        self.assertEqual(self.ea.closed_tickets, [])

    def test_stops_when_the_ea_does_not_answer(self):
        self.ea.answer = False
        self.assertEqual(self.hub.close_all()[0], 200)
        done = self.wait_until_done()
        self.assertEqual([r["status"] for r in done["results"]], ["no answer", "not tried"])
        self.assertEqual(self.ea.closed_tickets, [110])

    def test_the_endpoint_refuses_when_there_is_no_list(self):
        os.remove(self.trades)
        server = start_server(self.hub)
        try:
            port = server.server_address[1]
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/api/close_all", body="{}",
                         headers={"Content-Type": "application/json", "Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            body = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 409)
            self.assertIn("no current list", body["error"])
            self.assertEqual(self.ea.closed_tickets, [])
        finally:
            server.shutdown()
            server.server_close()


class OrdersViewTests(unittest.TestCase):
    """The orders the chart reads: open trades and the newest closed ones, in MT5 server seconds."""

    def make_hub(self):
        folder = tempfile.mkdtemp()
        trades = os.path.join(folder, "trades.csv")
        write_text(trades, TRADES_HEADER +
                   "OPEN,111,buy,0.01,1795789800,4100.00000,4090.00000,4110.00000,0,0.00000,-1.50,sig5\r\n"
                   "CLOSED,110,sell,0.02,1795789000,4120.00000,0.00000,4100.00000,1795789700,4105.00000,19.00,sig4\r\n")
        market = os.path.join(folder, "market.csv")
        write_live_market(market, account=5555)
        return H.Hub(temp_config(market_file=market, trades_file=trades, trades_max_age_seconds=3600))

    def test_open_and_closed_trades_come_as_chart_records(self):
        hub = self.make_hub()
        try:
            view = hub.orders_view()
        finally:
            hub.bridge.close()
        by_ticket = {record["ticket"]: record for record in view["orders"]}
        self.assertEqual(by_ticket[111]["state"], "open")
        self.assertEqual((by_ticket[111]["open_at"], by_ticket[111]["open_price"]), (1795789800, 4100.0))
        self.assertEqual((by_ticket[111]["stop_loss"], by_ticket[111]["take_profit"]), (4090.0, 4110.0))
        self.assertEqual(by_ticket[110]["state"], "closed")
        self.assertEqual((by_ticket[110]["close_at"], by_ticket[110]["close_price"]), (1795789700, 4105.0))
        self.assertIsNone(by_ticket[110]["stop_loss"])
        self.assertEqual(view["server_offset_seconds"], 10800)
        self.assertTrue(view["trades_fresh"])
        self.assertEqual(view["account"], 5555)
        self.assertEqual(view["symbol"], "XAUUSDm")
        self.assertTrue(view["account_is_demo"])

    def test_the_endpoint_answers_on_this_pc(self):
        hub = self.make_hub()
        server = start_server(hub)
        port = server.server_address[1]
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/orders", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(len(data["orders"]), 2)
        finally:
            server.shutdown()
            server.server_close()
            hub.bridge.close()


if __name__ == "__main__":
    unittest.main()
