"""Tests for the chart's reader of the order block (BlockFeed in app.py). The block is written by the layout-4 DLL
test build (the EA's side), under a test name, so no live block is touched. No MT5 is needed."""
import os
import queue
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER_PROJECT = os.path.join(os.path.dirname(HERE), "MT5-PlaceOrder")
sys.path.insert(0, ORDER_PROJECT)

import app as A  # noqa: E402
import bridge4 as B4  # noqa: E402
import layout_v4 as L  # noqa: E402
from bridge import now_us  # noqa: E402
from test_bridge4 import DLL_PATH, TEST_NAME, doubles, load_dll  # noqa: E402

ABSENT_NAME = "Local\\GoldOrderBridgeV4Absent"


def drain(listener):
    out = []
    while True:
        try:
            out.append(listener.get_nowait())
        except queue.Empty:
            return out


@unittest.skipUnless(os.path.exists(DLL_PATH), "build the layout-4 test DLL first (build_v4.bat)")
class BlockFeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dll = load_dll()
        assert cls.dll.G4_Open() == 1
        cls.writer = B4.Bridge4(TEST_NAME, writer=True)
        cls.writer.publish_params({**B4.DEFAULTS, "trading_enabled": 1.0, "environment": 1.0})

    def setUp(self):
        self.feed = A.LiveFeed(mt5=None)
        self.listener = self.feed.add_listener()
        self.block = A.BlockFeed(self.feed, name=TEST_NAME)

    def publish_market(self, account=5555, demo=1, bid=4100.5, ask=4100.8):
        now = self.dll.G4_NowUs()
        self.dll.G4_PublishMarket("XAUUSDm", "USD", doubles([bid, ask, 1.7e12, 1.7e9, 1.7e9, 10800, 1, account,
                                                             demo, 1, now, 0, 0, 0, 0, 0]))

    def publish_orders(self, rows):
        self.dll.G4_OrdersBegin()
        for index, row in enumerate(rows):
            self.dll.G4_OrderRow(index, doubles(row), "sig%d" % int(row[0]))
        self.dll.G4_OrdersEnd(len(rows))

    def test_the_orders_reach_the_page_and_an_unchanged_block_sends_nothing_more(self):
        self.publish_market()
        self.publish_orders([[777, 2, 0.01, 1795789800, 4100.0, 4105.0, 4090.0, -1.5]])
        self.block.poll_once()
        messages = drain(self.listener)
        self.assertEqual(len(messages), 1)
        message = messages[0]
        self.assertTrue(message["hub"])
        self.assertEqual(message["source"], "block")
        self.assertEqual((message["symbol"], message["account"], message["account_is_demo"]),
                         ("XAUUSDm", 5555, True))
        self.assertEqual(message["marked"], "DEMO")
        row = message["open"][0]
        self.assertEqual((row["ticket"], row["side"], row["lot"], row["earned"]), (777, "sell", 0.01, -1.5))
        self.assertEqual(row["opened"], 1795789800000)
        self.assertEqual(row["stop"], 4105.0)
        self.block.poll_once()
        self.block.poll_once()
        self.assertEqual(drain(self.listener), [])

    def test_each_tick_sends_the_price_now_of_the_open_orders(self):
        self.publish_market()
        self.publish_orders([[777, 2, 0.01, 1795789800, 4100.0, 4105.0, 4090.0, -1.5]])
        self.block.poll_once()
        message = drain(self.listener)[-1]
        self.assertEqual(message["open"][0]["price_now"], 4100.8)     # a sell closes at the ask
        self.publish_market(bid=4102.0, ask=4102.3)                   # the next tick, same orders
        self.block.poll_once()
        messages = drain(self.listener)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["open"][0]["price_now"], 4102.3)

    def test_a_tick_sends_nothing_when_no_order_is_open(self):
        self.publish_market()
        self.publish_orders([])
        self.block.poll_once()
        drain(self.listener)
        self.publish_market(bid=4103.0, ask=4103.3)
        self.block.poll_once()
        self.assertEqual(drain(self.listener), [])

    def test_a_change_is_sent_at_once_with_the_time_it_was_written(self):
        self.publish_market()
        self.publish_orders([[777, 2, 0.01, 1795789800, 4100.0, 4105.0, 4090.0, -1.5]])
        self.block.poll_once()
        drain(self.listener)
        self.publish_orders([[777, 2, 0.01, 1795789800, 4100.0, 4105.0, 4090.0, -1.5],
                             [778, 1, 0.02, 1795789900, 4101.0, 0.0, 0.0, 2.0]])
        self.block.poll_once()
        messages = drain(self.listener)
        self.assertEqual(len(messages), 1)
        self.assertEqual([r["ticket"] for r in messages[0]["open"]], [777, 778])
        stamp = messages[0]["block"]
        self.assertLessEqual(stamp["orders_updated_us"], stamp["seen_us"])
        self.assertLess(now_us() - stamp["orders_updated_us"], 5e6)

    def test_a_close_moves_the_order_to_the_closed_list(self):
        self.publish_market()
        self.publish_orders([])
        self.dll.G4_ClosedBegin()
        self.dll.G4_ClosedRow(0, doubles([700, 1, 0.02, 1795789000, 4120.0, 0.0, 4100.0, 1795789700, 4105.0, 19.0]),
                              "sig4")
        self.dll.G4_ClosedEnd(1)
        self.block.poll_once()
        message = drain(self.listener)[-1]
        self.assertEqual(message["open"], [])
        closed = message["closed"][0]
        self.assertEqual((closed["ticket"], closed["side"], closed["closed"], closed["close_price"]),
                         (700, "buy", 1795789700000, 4105.0))

    def test_no_block_says_so_and_sends_it_once(self):
        feed = A.LiveFeed(mt5=None)
        listener = feed.add_listener()
        block = A.BlockFeed(feed, name=ABSENT_NAME)
        block.poll_once()
        block.poll_once()
        messages = drain(listener)
        self.assertEqual(len(messages), 1)
        self.assertFalse(messages[0]["hub"])
        self.assertIn("not opened", messages[0]["reason"])

    def test_the_market_being_stale_marks_the_trades_stale(self):
        self.publish_market()
        self.publish_orders([])
        self.block.poll_once()
        self.assertTrue(drain(self.listener)[-1]["trades_fresh"])
        self.block.MARKET_MAX_AGE = 0.0  # every market write is now too old
        A.MARKET_MAX_AGE = 0.0
        block = A.BlockFeed(self.feed, name=TEST_NAME)
        block.poll_once()
        self.assertFalse(drain(self.listener)[-1]["trades_fresh"])
        A.MARKET_MAX_AGE = 3.0


if __name__ == "__main__":
    unittest.main()
