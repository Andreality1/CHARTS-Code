"""Tests for the orders link. The order page's hub (hub.py) gives its orders at /api/orders; app.py turns them
into the orders message the chart page draws, and sends the pages each change. No MT5 is needed here: a small
server stands in for the hub."""
import http.server
import json
import socket
import threading
import unittest

import app as A


def hub_answer(**changes):
    """An answer shaped like hub.py's /api/orders: one open order and one closed order, MT5 server seconds."""
    answer = {
        "now_utc": 1.0, "symbol": "XAUUSDm", "marked": "DEMO", "account": 5555, "account_is_demo": True,
        "trades_fresh": True, "server_offset_seconds": 10800,
        "orders": [
            {"ticket": 111, "state": "open", "side": "buy", "lots": 0.01, "open_at": 1795789800,
             "open_price": 4100.0, "stop_loss": 4090.0, "take_profit": 4110.0, "close_at": None,
             "close_price": None, "profit": -1.5, "comment": "sig5"},
            {"ticket": 110, "state": "closed", "side": "sell", "lots": 0.02, "open_at": 1795789000,
             "open_price": 4120.0, "stop_loss": None, "take_profit": 4100.0, "close_at": 1795789700,
             "close_price": 4105.0, "profit": 19.0, "comment": "sig4"},
        ],
    }
    answer.update(changes)
    return answer


class OrderMessageTests(unittest.TestCase):
    def test_hub_answer_becomes_open_and_closed_orders_in_milliseconds(self):
        message = A.order_message(hub_answer())
        self.assertTrue(message["hub"])
        self.assertEqual(message["symbol"], "XAUUSDm")
        self.assertEqual(message["marked"], "DEMO")
        self.assertEqual((message["account"], message["account_is_demo"]), (5555, True))
        self.assertEqual(len(message["open"]), 1)
        self.assertEqual(len(message["closed"]), 1)
        opened = message["open"][0]
        self.assertEqual(opened["opened"], 1795789800000)
        self.assertEqual((opened["side"], opened["lot"], opened["earned"]), ("buy", 0.01, -1.5))
        self.assertEqual((opened["stop"], opened["take"]), (4090.0, 4110.0))
        closed = message["closed"][0]
        self.assertEqual((closed["opened"], closed["closed"]), (1795789000000, 1795789700000))
        self.assertEqual(closed["close_price"], 4105.0)
        self.assertIsNone(closed["stop"])

    def test_no_orders_gives_empty_lists(self):
        message = A.order_message(hub_answer(orders=[]))
        self.assertEqual((message["open"], message["closed"]), ([], []))

    def test_offline_message_has_no_orders(self):
        message = A.offline_message("refused")
        self.assertFalse(message["hub"])
        self.assertEqual((message["open"], message["closed"]), ([], []))
        self.assertEqual(message["reason"], "refused")


class FakeHub(http.server.BaseHTTPRequestHandler):
    answer = None  # the JSON the fake hub sends; the tests change it

    def do_GET(self):
        body = json.dumps(FakeHub.answer).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def free_port():
    probe = socket.socket()
    try:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
    finally:
        probe.close()


class OrderFeedTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeHub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.feed = A.LiveFeed(mt5=None)  # the feed only needs MT5 for ticks, which these tests do not use
        self.orders = A.OrderFeed(self.feed, base_url=f"http://127.0.0.1:{self.server.server_address[1]}")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_first_answer_is_sent_and_an_unchanged_one_is_not(self):
        FakeHub.answer = hub_answer()
        listener = self.feed.add_listener()
        self.orders.poll_once()
        self.assertEqual(listener.get_nowait()["type"], "orders")
        self.orders.poll_once()
        self.assertTrue(listener.empty())

    def test_a_change_is_sent_to_the_pages(self):
        FakeHub.answer = hub_answer()
        listener = self.feed.add_listener()
        self.orders.poll_once()
        listener.get_nowait()
        FakeHub.answer = hub_answer(orders=[])
        self.orders.poll_once()
        self.assertEqual(listener.get_nowait()["open"], [])

    def test_a_page_that_connects_later_gets_the_newest_orders_at_once(self):
        FakeHub.answer = hub_answer()
        self.orders.poll_once()
        listener = self.feed.add_listener()
        self.assertEqual(len(listener.get_nowait()["open"]), 1)

    def test_hub_not_running_is_reported_and_no_orders_are_kept(self):
        self.orders.url = f"http://127.0.0.1:{free_port()}/api/orders"
        message = self.orders.poll_once()
        self.assertFalse(message["hub"])
        self.assertEqual(self.feed.orders["open"], [])

    def test_a_broken_answer_is_reported_not_raised(self):
        FakeHub.answer = ["not", "an", "object"]
        message = self.orders.poll_once()
        self.assertFalse(message["hub"])


class HubProxyTests(unittest.TestCase):
    def test_only_the_order_routes_are_passed_on(self):
        for path in ("/api/signal", "/api/close", "/api/close_all", "/api/parameters", "/api/status"):
            self.assertTrue(A.hub_route_allowed(path), path)
        for path in ("/api/records", "/api/interactions", "/api/log", "/api/../status", "/"):
            self.assertFalse(A.hub_route_allowed(path), path)

    def test_the_hub_answer_is_passed_on_unchanged(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeHub)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            FakeHub.answer = hub_answer()
            code, body = A.forward_to_hub("GET", "/api/status", base=f"http://127.0.0.1:{server.server_address[1]}")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body), hub_answer())
        finally:
            server.shutdown()
            server.server_close()

    def test_an_unreachable_hub_is_a_503_with_a_reason(self):
        code, body = A.forward_to_hub("GET", "/api/status", base=f"http://127.0.0.1:{free_port()}")
        self.assertEqual(code, 503)
        self.assertIn("not answering", json.loads(body)["error"])


if __name__ == "__main__":
    unittest.main()
