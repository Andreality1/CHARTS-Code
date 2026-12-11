"""Tests for web_bridge.py: what the chart page receives, when the feed counts as live, and the local HTTP stream.

The rules are tested with a fake feed and a fake clock. The server tests need Windows: they publish a real
shared-memory feed with feeder.Hub, as test_feeder.py does, and read it over HTTP.

Run from the python folder:  python -m unittest -v
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import threading
import time
import unittest

import feeder
import web_bridge as wb
from live_feed import FeedNotRunning, decode_feed, decode_ticks, encode_feed

NOW = 1_700_000_300.0
BARS = [[1_700_000_000.0 + 60 * i, 2650.0 + i, 2650.6 + i, 2649.8 + i, 2650.4 + i, 10.0 + i, 0.0, 30.0]
        for i in range(5)]
FORMING = [1_700_000_300.0, 2654.0, 2654.5, 2653.9, 2654.2, 4.0, 0.0, 30.0]
TICKS = [[float(seq), 1_700_000_300_000.0 + seq * 100, 2654.2, 2654.5, 0.0, 1.0, 2.0, 0.0] for seq in range(1, 4)]
# the server tests publish the numbers test_feeder.py uses
QUOTE = [2650.2, 2650.5, 0.0, 9.0, 1001.0, 0.0, 0.0, 30.0]
FORMING_LIVE = [1_700_000_060.0, 2650.5, 2651.5, 2650.0, 2651.0, 4.0, 0.0, 30.0]


def sample(bid: float = 2654.2, published_utc: int = 1_700_000_300, running: bool = True):
    """A feed laid out the way feeder.py lays it out, decoded the way the bridge reads it."""
    quote = [bid, bid + 0.3, 0.0, 9.0, published_utc * 1000.0 + 500, 2.0, 0.0, 30.0]
    blob = encode_feed("XAUUSDm", 1, 3, 0.001, 60, quote, FORMING, BARS, publishes=12,
                       published_utc=published_utc, running=running, seq=2, tick_capacity=20, ticks=TICKS)
    return decode_feed(blob), decode_ticks(blob)


class MessageTests(unittest.TestCase):
    def test_the_message_carries_the_whole_feed(self):
        snap, ticks = sample()
        msg = wb.feed_message("live", "", snap, ticks, 0.25, 5.0)
        self.assertEqual(msg["schema"], 1)
        self.assertEqual(msg["status"], "live")
        self.assertEqual(msg["symbol"], "XAUUSDm")
        self.assertEqual(msg["timeframe"], "M1")
        self.assertEqual(msg["digits"], 3)
        self.assertEqual(msg["publishes"], 12)
        self.assertEqual(msg["newest_seq"], 3)
        self.assertEqual(msg["quote"], {"bid": 2654.2, "ask": 2654.5, "spread_points": 30,
                                        "time_msc": 1_700_000_300_500})
        self.assertEqual(msg["forming"], {"t": 1_700_000_300, "o": 2654.0, "h": 2654.5, "l": 2653.9,
                                          "c": 2654.2, "v": 4})
        # every closed bar the feed holds, oldest first: the same data a direct reader gets
        self.assertEqual(len(msg["bars"]), len(snap.closed))
        self.assertEqual([b["t"] for b in msg["bars"]],
                         [1_700_000_000, 1_700_000_060, 1_700_000_120, 1_700_000_180, 1_700_000_240])
        self.assertEqual([t["seq"] for t in msg["ticks"]], [1, 2, 3])     # as the feed stores them
        self.assertEqual(msg["feeder_to_bridge_ms"], 0.25)

    def test_a_waiting_message_has_no_data_and_says_why(self):
        msg = wb.feed_message("waiting", "waiting for the feeder (Local)", None, None, None, 1.0)
        self.assertEqual(msg["schema"], 1)
        self.assertEqual(msg["status"], "waiting")
        self.assertIsNone(msg["quote"])
        self.assertEqual(msg["bars"], [])
        self.assertEqual(msg["ticks"], [])
        self.assertIn("waiting for the feeder", msg["note"])

    def test_the_feeder_to_bridge_time_is_reported_only_while_live(self):
        snap, ticks = sample()
        self.assertIsNone(wb.feed_message("STALE", "", snap, ticks, 0.25, 1.0)["feeder_to_bridge_ms"])

    def test_the_message_is_plain_json_that_reads_back_unchanged(self):
        snap, ticks = sample()
        msg = wb.feed_message("live", "", snap, ticks, 0.1, 1.0)
        self.assertEqual(json.loads(json.dumps(msg)), msg)


class StatusTests(unittest.TestCase):
    def test_without_a_snapshot_the_feed_is_waiting(self):
        self.assertEqual(wb.status_of(None, False, NOW), "waiting")

    def test_a_feeder_that_stopped_cleanly_is_stopped(self):
        snap, _ = sample(running=False)
        self.assertEqual(wb.status_of(snap, False, NOW), "STOPPED")

    def test_a_recent_write_while_connected_is_live(self):
        snap, _ = sample()
        self.assertEqual(wb.status_of(snap, True, NOW + 1), "live")

    def test_no_write_for_longer_than_the_limit_is_stale(self):
        snap, _ = sample()
        self.assertEqual(wb.status_of(snap, True, NOW + wb.STALE_AFTER_S + wb.WRITE_GRACE_S + 1), "STALE")

    def test_a_snapshot_without_a_connection_is_stale(self):
        snap, _ = sample()
        self.assertEqual(wb.status_of(snap, False, NOW), "STALE")


class ServingRuleTests(unittest.TestCase):
    def test_only_this_servers_own_names_are_accepted(self):
        self.assertTrue(wb.host_allowed("127.0.0.1:8765", 8765))
        self.assertTrue(wb.host_allowed("localhost:8765", 8765))
        self.assertTrue(wb.host_allowed("LocalHost:8765", 8765))
        self.assertFalse(wb.host_allowed("evil.example:8765", 8765))      # a page from another site
        self.assertFalse(wb.host_allowed("127.0.0.1:9999", 8765))
        self.assertFalse(wb.host_allowed(None, 8765))

    def test_the_pages_are_the_files_in_the_web_folder(self):
        for path, (name, _) in wb.PAGES.items():
            self.assertTrue(os.path.isfile(os.path.join(wb.WEB_DIR, name)), path)
        self.assertNotIn("/../feeder.py", wb.PAGES)


class FakeWake:
    def __init__(self) -> None:
        self.rang = False
        self.closed = False

    def wait(self, timeout_ms: int) -> bool:
        return self.rang

    def close(self) -> None:
        self.closed = True


class FakeFeed:
    """Stands in for LiveFeed: returns what the test sets, and records when it is closed."""

    def __init__(self, snap, ticks) -> None:
        self.snap, self.ticks = snap, ticks
        self.wake = FakeWake()
        self.closed = False

    def read_all(self):
        return self.snap, self.ticks

    def open_wake(self) -> FakeWake:
        return self.wake

    def close(self) -> None:
        self.closed = True


class FeedRuleTests(unittest.TestCase):
    """The bridge's rules, driven step by step with a fake feed and a fake clock (no shared memory)."""

    def setUp(self) -> None:
        self.now = NOW
        self.available = True
        self.feed = FakeFeed(*sample())
        self.bridge = wb.FeedBridge("Local\\TEST_FEED", open_feed=self._open, wall=lambda: self.now)

    def _open(self, name: str) -> FakeFeed:
        if not self.available:
            raise FeedNotRunning(f"no publisher named {name}")
        return self.feed

    def state(self) -> dict:
        return json.loads(self.bridge.latest()[1])

    def test_waits_for_the_feeder_then_follows_it(self):
        self.available = False
        self.bridge._connect()
        self.bridge._publish()
        self.assertEqual(self.state()["status"], "waiting")
        self.assertIn("waiting for the feeder", self.state()["note"])
        self.available = True
        self.bridge._connect()
        self.bridge._publish()
        self.assertEqual(self.state()["status"], "live")
        self.assertEqual(len(self.state()["bars"]), len(BARS))          # all of them, as the block holds them

    def test_each_write_is_published_once_and_idle_time_publishes_nothing(self):
        self.bridge._connect()
        self.bridge._publish()
        version, _ = self.bridge.latest()
        self.bridge._follow()                                           # no write: nothing new to say
        self.assertEqual(self.bridge.latest()[0], version)
        self.feed.snap, self.feed.ticks = sample(bid=2655.0, published_utc=1_700_000_301)
        self.feed.wake.rang = True
        self.now = NOW + 1
        self.bridge._follow()
        newer, body = self.bridge.latest()
        self.assertGreater(newer, version)
        self.assertEqual(json.loads(body)["quote"]["bid"], 2655.0)

    def test_silence_longer_than_the_limit_is_stale_and_lets_the_feed_go(self):
        self.bridge._connect()
        self.bridge._publish()
        self.now = NOW + wb.STALE_AFTER_S + wb.WRITE_GRACE_S + 1
        self.bridge._follow()
        self.assertEqual(self.state()["status"], "STALE")
        self.assertIn("no write from the feeder", self.state()["note"])
        self.assertTrue(self.feed.closed)
        self.assertTrue(self.feed.wake.closed)

    def test_a_stopped_feeder_is_reported_and_a_restarted_one_is_picked_up(self):
        self.bridge._connect()
        self.bridge._publish()
        self.feed.snap, self.feed.ticks = sample(running=False)
        self.feed.wake.rang = True
        self.bridge._follow()
        self.assertEqual(self.state()["status"], "STOPPED")
        self.assertTrue(self.feed.closed)                               # let go, so a new feeder starts clean
        self.feed = FakeFeed(*sample(bid=2660.0, published_utc=1_700_000_350))
        self.now = 1_700_000_350.0
        self.bridge._connect()
        self.bridge._publish()
        self.assertEqual(self.state()["status"], "live")
        self.assertEqual(self.state()["quote"]["bid"], 2660.0)


@unittest.skipUnless(sys.platform == "win32", "shared memory needs Windows")
class ServerTests(unittest.TestCase):
    """The real path: a feeder.Hub publishes, the bridge reads it, and HTTP clients receive it."""

    def setUp(self) -> None:
        self.name = f"Local\\MT5LIVE_TEST_WEB_{os.getpid()}"
        self.hub = feeder.Hub(self.name, "XAUUSDm", 3, 0.001, 1, 5, 4)
        self.hub.ring = [[1.0, 1000.0, 2650.1, 2650.4, 0.0, 7.0, 0.0, 0.0],
                         [2.0, 1001.0, 2650.2, 2650.5, 0.0, 8.0, 0.0, 0.0]]
        self.hub.tick_seq = 2
        self.hub.set_ticks()
        self.hub.set_closed([[1_700_000_000.0, 2650.0, 2651.0, 2649.0, 2650.5, 10.0, 0.0, 30.0]])
        self.hub.publish(QUOTE, FORMING_LIVE)
        self.bridge = wb.FeedBridge(self.name)
        self.server = wb.BridgeServer(("127.0.0.1", 0), self.bridge)
        self.port = self.server.server_address[1]
        self.bridge.start()
        self.serving = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.serving.start()
        self.wait_until_live()

    def tearDown(self) -> None:
        self.bridge.stop()
        self.server.shutdown()
        self.server.server_close()
        self.serving.join(5)
        self.hub.close()

    def wait_until_live(self) -> None:
        deadline = time.monotonic() + 5
        while json.loads(self.bridge.latest()[1]).get("status") != "live":
            if time.monotonic() > deadline:
                self.fail("the bridge never reported the feed as live")
            time.sleep(0.02)

    def open_get(self, path: str, host: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path, headers={"Host": host or f"127.0.0.1:{self.port}"})
        return conn, conn.getresponse()

    @staticmethod
    def read_state(resp, wanted, tries: int = 500) -> dict:
        """Read the stream until a state arrives that `wanted` accepts. Comments and retry lines are skipped."""
        for _ in range(tries):
            line = resp.readline()
            if not line:
                break
            if line.startswith(b"data: "):
                message = json.loads(line[len(b"data: "):])
                if wanted(message):
                    return message
        raise AssertionError("no matching state arrived on the stream")

    def test_the_state_endpoint_returns_the_latest_write_as_json(self):
        conn, resp = self.open_get("/api/state")
        self.assertEqual(resp.status, 200)
        message = json.loads(resp.read())
        conn.close()
        self.assertEqual(message["schema"], 1)
        self.assertEqual(message["status"], "live")
        self.assertEqual(message["quote"]["bid"], 2650.2)
        self.assertEqual(message["forming"]["c"], 2651.0)
        self.assertEqual([b["c"] for b in message["bars"]], [2650.5])
        self.assertEqual([t["seq"] for t in message["ticks"]], [1, 2])
        self.assertEqual(message["newest_seq"], 2)

    def test_the_stream_delivers_each_write_to_the_page(self):
        conn, resp = self.open_get("/api/stream")
        self.assertEqual(resp.status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/event-stream"))
        first = self.read_state(resp, lambda m: m["status"] == "live")
        self.assertEqual(first["quote"]["bid"], 2650.2)
        self.hub.publish([2650.9, 2651.2, 0.0, 9.0, 1002.0, 0.0, 0.0, 30.0], FORMING_LIVE)
        second = self.read_state(resp, lambda m: m["quote"]["bid"] == 2650.9)
        self.assertEqual(second["status"], "live")
        conn.close()

    def test_a_request_under_another_host_name_is_refused(self):
        conn, resp = self.open_get("/api/state", host=f"evil.example:{self.port}")
        self.assertEqual(resp.status, 403)
        conn.close()

    def test_only_the_chart_pages_are_served(self):
        conn, resp = self.open_get("/")
        self.assertEqual(resp.status, 200)
        self.assertIn(b"<canvas", resp.read())
        conn.close()
        for path in ("/feeder.py", "/..%2Ffeeder.py", "/api/unknown"):
            conn, resp = self.open_get(path)
            self.assertEqual(resp.status, 404, path)
            conn.close()

    def test_a_second_bridge_cannot_take_the_same_port(self):
        with self.assertRaises(OSError):
            wb.BridgeServer(("127.0.0.1", self.port), wb.FeedBridge(self.name))


if __name__ == "__main__":
    unittest.main()
