"""Tests for the layout-4 block: the DLL (GoldOrderBridge4_test_x64.dll, the EA's side) against bridge4.Bridge4
(the hub's and the chart's side). Both use a test mapping name, so no live block is touched."""
import ctypes
import os
import time
import unittest
from ctypes import c_double, c_int, c_longlong, c_wchar_p, POINTER

import bridge4 as B4
import gen_layout4_h
import layout_v4 as L
from bridge import BridgeError

HERE = os.path.dirname(os.path.abspath(__file__))
DLL_PATH = os.path.join(HERE, "build", "GoldOrderBridge4_test_x64.dll")
TEST_NAME = "Local\\GoldOrderBridgeV4Test"


def load_dll():
    dll = ctypes.WinDLL(DLL_PATH)
    dll.G4_Version.restype = c_int
    dll.G4_Open.restype = c_int
    dll.G4_SetInfo.argtypes = [c_int, c_longlong]
    dll.G4_ReadParams.argtypes = [POINTER(c_double), c_int]
    dll.G4_ReadParams.restype = c_int
    dll.G4_Heartbeat.restype = c_int
    dll.G4_HubAge.restype = c_int
    dll.G4_NowUs.restype = c_double
    dll.G4_WaitOrder.argtypes = [c_int]
    dll.G4_WaitOrder.restype = c_int
    dll.G4_TakeOrder.argtypes = [POINTER(c_int), POINTER(c_int), POINTER(c_int), POINTER(c_double),
                                 POINTER(c_double), POINTER(c_double), POINTER(c_longlong), POINTER(c_longlong),
                                 POINTER(c_double)]
    dll.G4_TakeOrder.restype = c_int
    dll.G4_PostResult.argtypes = [c_int, c_int, c_int, c_int, c_longlong] + [c_double] * 8
    dll.G4_PostResult.restype = c_int
    dll.G4_PublishMarket.argtypes = [c_wchar_p, c_wchar_p, POINTER(c_double)]
    dll.G4_PublishMarket.restype = c_int
    dll.G4_OrdersBegin.restype = c_int
    dll.G4_OrderRow.argtypes = [c_int, POINTER(c_double), c_wchar_p]
    dll.G4_OrderRow.restype = c_int
    dll.G4_OrdersEnd.argtypes = [c_int]
    dll.G4_ClosedBegin.restype = c_int
    dll.G4_ClosedRow.argtypes = [c_int, POINTER(c_double), c_wchar_p]
    dll.G4_ClosedRow.restype = c_int
    dll.G4_ClosedEnd.argtypes = [c_int]
    dll.G4_BarsBegin.argtypes = [c_int]
    dll.G4_BarsBegin.restype = c_int
    dll.G4_BarRow.argtypes = [c_int, POINTER(c_double)]
    dll.G4_BarRow.restype = c_int
    dll.G4_BarsEnd.argtypes = [c_int, c_longlong]
    dll.G4_BarsEnd.restype = c_int
    return dll


def doubles(values):
    return (c_double * len(values))(*values)


@unittest.skipUnless(os.path.exists(DLL_PATH), "build the layout-4 test DLL first (build_v4.bat)")
class BlockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dll = load_dll()
        assert cls.dll.G4_Open() == 1
        cls.hub = B4.Bridge4(TEST_NAME, writer=True)

    def drain(self):
        self.hub.drain_results()
        self.hub.take_records()

    def take_all(self):
        """Takes every waiting order as the EA would, and returns them."""
        out = []
        while True:
            i, k, s = c_int(), c_int(), c_int()
            v, st, tk, w = c_double(), c_double(), c_double(), c_double()
            t, cr = c_longlong(), c_longlong()
            if self.dll.G4_TakeOrder(ctypes.byref(i), ctypes.byref(k), ctypes.byref(s), ctypes.byref(v),
                                     ctypes.byref(st), ctypes.byref(tk), ctypes.byref(t), ctypes.byref(cr),
                                     ctypes.byref(w)) != 1:
                return out
            out.append({"id": i.value, "kind": k.value, "side": s.value, "volume": v.value, "stop": st.value,
                        "take": tk.value, "ticket": t.value, "created": cr.value, "written": w.value})

    def test_header_is_layout_four(self):
        self.assertTrue(self.hub.layout_ok())
        self.assertEqual(self.dll.G4_Version(), L.ABI)

    def test_generated_header_is_up_to_date(self):
        with open(os.path.join(HERE, "GoldOrderLayout4.h"), encoding="ascii") as f:
            self.assertEqual(f.read(), gen_layout4_h.header_text())

    def test_params_written_by_the_hub_are_read_by_the_ea(self):
        values = dict(B4.DEFAULTS)
        values.update({"trading_enabled": 1.0, "volume": 0.02})
        version = self.hub.publish_params(values)
        block = (c_double * 16)()
        self.assertEqual(self.dll.G4_ReadParams(block, 16), version)
        self.assertEqual(block[0], 1.0)
        self.assertAlmostEqual(block[1], 0.02)
        read_version, read_values = self.hub.read_params()
        self.assertEqual(read_version, version)
        self.assertAlmostEqual(read_values["volume"], 0.02)

    def test_market_published_by_the_ea_is_read_by_the_hub(self):
        now = self.dll.G4_NowUs()
        self.dll.G4_PublishMarket("XAUUSDm", "USD",
                                  doubles([4100.5, 4100.8, 1.7e12, 1.7e9, 1.7e9, 10800, 1, 5555, 1, 1,
                                           now, 1.7e9, 4100.0, 4101.0, 4099.0, 4100.5]))
        market = self.hub.market()
        self.assertEqual(market["symbol"], "XAUUSDm")
        self.assertEqual(market["currency"], "USD")
        self.assertAlmostEqual(market["bid"], 4100.5)
        self.assertTrue(market["demo"])
        self.assertEqual(market["account"], 5555)
        snap = self.hub.market_snapshot(3)
        self.assertTrue(snap["fresh"])
        self.assertEqual(snap["server_offset_seconds"], 10800)
        self.assertEqual(snap["period"], "M1")

    def test_order_goes_from_the_hub_to_the_ea_and_the_outcome_comes_back(self):
        self.drain()
        sid = self.hub.publish_signal(1, 0.02, 3.0, 5.0)
        self.assertTrue(self.hub.status()["signal_pending"])
        taken = self.take_all()
        self.assertEqual(len(taken), 1)
        self.assertEqual(taken[0]["id"], sid)
        self.assertEqual((taken[0]["kind"], taken[0]["side"]), (1, 1))
        self.assertAlmostEqual(taken[0]["volume"], 0.02)
        self.assertAlmostEqual(taken[0]["stop"], 3.0)
        self.assertFalse(self.hub.status()["signal_pending"])
        now = self.dll.G4_NowUs()
        self.assertEqual(self.dll.G4_PostResult(sid, 1, 0, 1, 555, 0.02, 4101.2, 4098.2, 4106.2,
                                                taken[0]["written"], now, now + 5, now + 900), 1)
        results = self.hub.drain_results()
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual((res["id"], res["status"], res["ticket"], res["side"]), (sid, "placed", 555, "buy"))
        self.assertAlmostEqual(res["requested_stop"], 3.0)
        self.assertAlmostEqual(res["confirmed_us"] - res["sent_us"], 895.0, places=3)
        self.assertEqual(self.hub.read_result()["id"], sid)
        self.assertEqual([r["id"] for r in self.hub.take_records()], [sid])
        self.assertEqual(self.hub.take_records(), [])     # each outcome is recorded once

    def test_a_close_is_an_order_with_kind_two_and_the_ticket(self):
        self.drain()
        sid = self.hub.publish_signal(1, 0, 555.0, 0.0)
        taken = self.take_all()
        self.assertEqual((taken[0]["id"], taken[0]["kind"], taken[0]["ticket"]), (sid, 2, 555))

    def test_a_full_order_queue_refuses_and_counts_the_refusal(self):
        self.drain()
        self.take_all()
        for _ in range(L.ORDER_SLOTS):
            self.hub.publish_signal(2, 0.01, 1.0, 1.0)
        with self.assertRaises(BridgeError):
            self.hub.publish_signal(2, 0.01, 1.0, 1.0)
        self.assertEqual(len(self.take_all()), L.ORDER_SLOTS)

    def test_a_full_result_ring_keeps_the_count_and_drains_again(self):
        self.drain()
        now = self.dll.G4_NowUs()
        for i in range(L.RESULT_SLOTS):
            self.assertEqual(self.dll.G4_PostResult(100 + i, 2, 6, 1, 0, 0.01, 0, 0, 0, now, now, 0, 0), 1)
        self.assertEqual(self.dll.G4_PostResult(999, 2, 6, 1, 0, 0.01, 0, 0, 0, now, now, 0, 0), 0)
        self.assertEqual(len(self.hub.drain_results()), L.RESULT_SLOTS)
        self.assertEqual(self.dll.G4_PostResult(1000, 2, 6, 1, 0, 0.01, 0, 0, 0, now, now, 0, 0), 1)
        self.drain()

    def test_orders_closed_trades_and_candles_are_read_back(self):
        open_row = doubles([777, 2, 0.01, 1795789800, 4100.0, 4105.0, 4090.0, -1.5])
        self.assertEqual(self.dll.G4_OrdersBegin(), 1)
        self.assertEqual(self.dll.G4_OrderRow(0, open_row, "sig9"), 1)
        self.assertEqual(self.dll.G4_OrdersEnd(1), 1)
        orders = self.hub.orders()
        self.assertEqual(len(orders), 1)
        self.assertEqual((orders[0]["ticket"], orders[0]["side"], orders[0]["comment"]), (777, 2, "sig9"))
        self.assertAlmostEqual(orders[0]["profit"], -1.5)

        closed_row = doubles([700, 1, 0.02, 1795789000, 4120.0, 0.0, 4100.0, 1795789700, 4105.0, 19.0])
        self.dll.G4_ClosedBegin()
        self.dll.G4_ClosedRow(0, closed_row, "sig4")
        self.dll.G4_ClosedEnd(1)
        closed = self.hub.closed()
        self.assertEqual((closed[0]["ticket"], closed[0]["close_time"], closed[0]["close_price"]),
                         (700, 1795789700, 4105.0))

        bar_a = doubles([1795789800, 4100.0, 4101.0, 4099.0, 4100.5])
        bar_b = doubles([1795789860, 4100.5, 4102.0, 4100.0, 4101.5])
        self.dll.G4_BarsBegin(1)
        self.dll.G4_BarRow(0, bar_a)
        self.dll.G4_BarRow(1, bar_b)
        self.dll.G4_BarsEnd(2, 1795789860)
        period, last, items = self.hub.bars()
        self.assertEqual((period, last, len(items)), (1, 1795789860, 2))
        self.assertAlmostEqual(items[1]["close"], 4101.5)

        trades = self.hub.trades_snapshot(3)
        self.assertEqual(trades["open"][0]["ticket"], 777)
        self.assertEqual(trades["open"][0]["side"], "sell")
        self.assertEqual(trades["closed"][0]["ticket"], 700)
        self.assertEqual(trades["closed"][0]["close_at"], 1795789700)
        self.assertEqual(len(self.hub.bars_snapshot(3)["items"]), 2)

    def test_open_trades_carry_the_price_now_and_follow_each_tick(self):
        self.drain()
        self.dll.G4_PublishMarket("XAUUSDm", "USD", doubles([4101.0, 4101.3, 1.7e12, 1.7e9, 1.7e9, 10800, 1, 5555,
                                                             1, 1, self.dll.G4_NowUs(), 0, 0, 0, 0, 0]))
        self.dll.G4_OrdersBegin()
        self.dll.G4_OrderRow(0, doubles([801, 1, 0.01, 1795789800, 4100.0, 0, 0, 2.0]), "sig1")
        self.dll.G4_OrderRow(1, doubles([802, 2, 0.01, 1795789800, 4100.0, 0, 0, -1.0]), "sig2")
        self.dll.G4_OrdersEnd(2)
        prices = {r["ticket"]: r["price_now"] for r in self.hub.open_view(3)["open"]}
        self.assertEqual(prices, {801: 4101.0, 802: 4101.3})   # a buy closes at the bid, a sell at the ask
        # the next tick: the market and the profit both move
        self.dll.G4_PublishMarket("XAUUSDm", "USD", doubles([4102.5, 4102.8, 1.7e12, 1.7e9, 1.7e9, 10800, 1, 5555,
                                                             1, 1, self.dll.G4_NowUs(), 0, 0, 0, 0, 0]))
        self.dll.G4_OrdersBegin()
        self.dll.G4_OrderRow(0, doubles([801, 1, 0.01, 1795789800, 4100.0, 0, 0, 25.0]), "sig1")
        self.dll.G4_OrderRow(1, doubles([802, 2, 0.01, 1795789800, 4100.0, 0, 0, -30.0]), "sig2")
        self.dll.G4_OrdersEnd(2)
        rows = {r["ticket"]: r for r in self.hub.open_view(3)["open"]}
        self.assertEqual((rows[801]["price_now"], rows[801]["profit"]), (4102.5, 25.0))
        self.assertEqual((rows[802]["price_now"], rows[802]["profit"]), (4102.8, -30.0))

    def test_heartbeat_hub_clock_and_ea_info(self):
        before = self.hub.status()["heartbeat"]
        self.dll.G4_Heartbeat()
        self.dll.G4_Heartbeat()
        self.assertEqual(self.hub.status()["heartbeat"], before + 2)
        self.hub.touch_hub()
        self.assertIn(self.dll.G4_HubAge(), (0, 1))
        self.dll.G4_SetInfo(8, 1234)
        market = self.hub.market()
        self.assertEqual((market["ea_version"], market["ea_started"]), (8, 1234))

    def test_the_chart_can_see_each_change_by_the_state_counter(self):
        before = self.hub.seq_snapshot()["state"]
        self.dll.G4_PublishMarket("XAUUSDm", "USD", doubles([1, 2, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0]))
        self.assertEqual(self.hub.seq_snapshot()["state"], before + 1)


if __name__ == "__main__":
    unittest.main()
