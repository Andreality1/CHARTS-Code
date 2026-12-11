"""Tests for the layout-4 hub (hub4.py): the page's orders go through the block to the EA (the test DLL plays the
EA), the outcomes are recorded in records\\orders.csv, every interaction in records\\interactions.csv, and the pages
read the same files back. Test names only: no live block or port is touched."""
import csv
import http.client
import json
import os
import tempfile
import threading
import unittest

import hub as H
import hub4
import records
from test_bridge4 import TEST_NAME, DLL_PATH, doubles, load_dll
from ctypes import c_double

HERE = os.path.dirname(os.path.abspath(__file__))


def make_hub(records_dir):
    config = {"host": "127.0.0.1", "port": 0, "mapping_name": TEST_NAME, "layout": 4,
              "params_file": os.path.join(records_dir, "params.json"), "heartbeat_timeout_seconds": 10,
              "records_dir": records_dir}
    return hub4.Hub4(config)


@unittest.skipUnless(os.path.exists(DLL_PATH), "build the layout-4 test DLL first (build_v4.bat)")
class HubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dll = load_dll()
        assert cls.dll.G4_Open() == 1

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="hub4_")
        self.hub = make_hub(self.folder)
        self.hub.bridge.drain_results()
        self.hub.bridge.take_records()
        handler = hub4.make_handler()
        self.server = H.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.hub = self.hub
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.hub.close()

    def call(self, method, path, payload=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        head = {"Host": host or f"127.0.0.1:{self.port}", "Content-Type": "application/json"}
        conn.request(method, path, None if payload is None else json.dumps(payload), head)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw or "{}")

    def arm_demo(self):
        """What the order page does for DEMO: the toggle, then the checkbox."""
        for name in ("run_demo", "allow_demo"):
            version, errors = self.hub.update({name: True})
            self.assertIsNotNone(version, errors)

    def ea_post(self, order_id, status, ticket, price, when_written):
        now = self.dll.G4_NowUs()
        return self.dll.G4_PostResult(order_id, status, 0, 1, ticket, 0.01, price, 0.0, 0.0,
                                      when_written, now, now + 5, now + 800)

    def rows(self, name):
        path = os.path.join(self.folder, name)
        if not os.path.exists(path):
            return []
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def test_an_order_is_queued_taken_answered_and_recorded(self):
        self.arm_demo()
        code, payload = self.call("POST", "/api/signal", {"side": "buy", "volume": 0.01,
                                                          "stop_distance": 3.0, "take_distance": 5.0})
        self.assertEqual(code, 200, payload)
        sid = payload["signal_id"]
        taken = self.ea_take_via_dll()
        self.assertEqual(taken[0], sid)
        self.assertEqual(self.ea_post(sid, 1, 4242, 4101.5, taken[7]), 1)
        self.hub.record_once()
        orders = self.rows("orders.csv")
        self.assertEqual(len(orders), 1)
        self.assertEqual((orders[0]["status"], orders[0]["ticket"], orders[0]["side"]), ("placed", "4242", "buy"))
        self.assertEqual(orders[0]["requested_stop"], "3.0")
        self.assertNotEqual(orders[0]["confirmed_us"], "")
        actions = [(r["source"], r["action"], r["result"]) for r in self.rows("interactions.csv")]
        self.assertIn(("page", "parameters", "accepted"), actions)
        self.assertIn(("page", "order", "queued"), actions)
        self.assertIn(("ea", "outcome", "placed"), actions)
        code, page = self.call("GET", "/api/records")
        self.assertEqual(page["rows"][-1]["ticket"], "4242")
        code, page = self.call("GET", "/api/interactions")
        self.assertTrue(any(r["action"] == "outcome" for r in page["rows"]))
        trades = self.call("GET", "/api/trades")[1]
        self.assertEqual(trades["placed"][0]["ticket"], 4242)

    def ea_take_via_dll(self):
        from ctypes import byref, c_int, c_longlong
        i, k, s = c_int(), c_int(), c_int()
        v, st, tk, w = c_double(), c_double(), c_double(), c_double()
        t, cr = c_longlong(), c_longlong()
        if self.dll.G4_TakeOrder(byref(i), byref(k), byref(s), byref(v), byref(st), byref(tk), byref(t), byref(cr),
                                 byref(w)) != 1:
            self.fail("the EA found no order")
        return i.value, k.value, s.value, v.value, st.value, tk.value, t.value, w.value

    def test_an_order_with_nothing_marked_is_refused_and_recorded(self):
        self.hub.update({"allow_demo": False})     # the hub starts with DEMO marked: take the mark off
        code, payload = self.call("POST", "/api/signal", {"side": "buy", "volume": 0.01,
                                                          "stop_distance": 3.0, "take_distance": 5.0})
        self.assertEqual(code, 409)
        self.hub.record_once()
        row = [r for r in self.rows("interactions.csv") if r["action"] == "order"][-1]
        self.assertEqual(row["result"], "refused")
        self.assertIn("Nothing is marked", row["message"])

    def test_a_close_is_recorded_as_queued_and_the_chart_can_log_an_action(self):
        self.arm_demo()
        code, payload = self.call("POST", "/api/close", {"ticket": 4242})
        self.assertEqual(code, 200, payload)
        self.ea_take_via_dll()          # take it, so the queue is empty for the next test
        self.hub.record_once()
        close = [r for r in self.rows("interactions.csv") if r["action"] == "close"][-1]
        self.assertEqual((close["result"], close["detail"]), ("queued", '{"ticket": 4242}'))
        code, payload = self.call("POST", "/api/log", {"source": "chart", "action": "symbol",
                                                       "detail": {"symbol": "XAUUSDm"}, "result": "ok"})
        self.assertEqual(code, 200)
        self.hub.record_once()
        symbol = [r for r in self.rows("interactions.csv") if r["action"] == "symbol"][-1]
        self.assertEqual((symbol["source"], symbol["result"]), ("chart", "ok"))

    def test_the_pages_read_the_live_market_from_the_block(self):
        now = self.dll.G4_NowUs()
        self.dll.G4_PublishMarket("XAUUSDm", "USD", doubles([4100.5, 4100.8, 1.7e12, 1.7e9, 1.7e9, 10800, 1, 5555,
                                                             1, 1, now, 0, 0, 0, 0, 0]))
        code, market = self.call("GET", "/api/market")
        self.assertEqual(code, 200)
        self.assertTrue(market["fresh"])
        self.assertEqual(market["symbol"], "XAUUSDm")
        self.assertEqual(market["account"], 5555)

    @staticmethod
    def read_event(resp):
        """The next data event of the stream, as a dict."""
        while True:
            line = resp.fp.readline()
            if not line:
                raise AssertionError("the stream ended")
            if line.startswith(b"data: "):
                return json.loads(line[6:].decode("utf-8"))

    def test_the_stream_pushes_each_market_tick_at_once(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/api/stream", headers={"Host": f"127.0.0.1:{self.port}"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        first = self.read_event(resp)
        self.assertEqual(first["type"], "live")
        self.assertIn("full", first)            # the closed and placed lists come with the first message
        now = self.dll.G4_NowUs()
        self.dll.G4_PublishMarket("XAUUSDm", "USD", doubles([4123.25, 4123.55, 1.7e12, 1.7e9, 1.7e9, 10800, 1, 5555,
                                                             1, 1, now, 0, 0, 0, 0, 0]))
        self.hub.notify()                       # the EA's ring does this in the running hub
        pushed = None
        for _ in range(20):
            event = self.read_event(resp)
            if event["market"]["bid"] == 4123.25:
                pushed = event
                break
        conn.close()
        self.assertIsNotNone(pushed, "the new tick never reached the stream")
        self.assertNotIn("full", pushed)        # nothing closed or placed changed: only the market and open list

    def test_a_request_from_another_host_is_refused(self):
        code, payload = self.call("GET", "/api/records", host="evil.example:80")
        self.assertEqual(code, 403)

    def test_the_record_survives_a_restart_without_a_second_header(self):
        self.arm_demo()
        self.hub.close()
        again = make_hub(self.folder)
        again.log("hub", "restart", {}, "ok", "")
        again.close()
        with open(os.path.join(self.folder, "interactions.csv"), encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines.count(",".join(records.INTERACTION_COLUMNS)), 1)
        self.hub = make_hub(self.folder)   # so tearDown closes an open log


if __name__ == "__main__":
    unittest.main()
