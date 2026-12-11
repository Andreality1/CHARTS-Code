"""Checks the tick-ingest logic of LiveShmPublisher.mq5 (IngestTicks and PushTick).

MT5 cannot run here, so IngestModel repeats the same steps in Python and runs them against a
fake tick history that behaves like CopyTicks(). If IngestTicks() in the EA changes, change
IngestModel here too, or these tests stop describing the EA.
"""

from __future__ import annotations

import random
import unittest

NOW = 2_000          # every test tick starts at 1000 ms, so all of them lie inside the last minute
PRICE = 2650.0


class FakeHistory:
    """CopyTicks(from_msc, count): the first `count` visible ticks with time_msc >= from_msc, oldest first.

    A tick is (time_msc, bid, ask, last, volume, flags, volume_real). `volume` numbers the ticks 1, 2, 3...
    """

    def __init__(self, ticks=()) -> None:
        self.all = list(ticks)
        self.visible = 0

    def reveal(self, n: int) -> None:
        self.visible = min(len(self.all), self.visible + n)

    def copy_ticks(self, from_msc: int, count: int):
        out = []
        for t in self.all[: self.visible]:
            if t[0] >= from_msc:
                out.append(t)
                if len(out) == count:
                    break
        return out


def numbered_ticks(n: int, rnd: random.Random | None = None, max_step: int = 2, start_msc: int = 1000):
    """n ticks with non-decreasing time_msc. A step of 0 puts several ticks into the same millisecond."""
    rnd = rnd or random.Random(0)
    out, msc = [], start_msc
    for i in range(n):
        msc += rnd.randint(0, max_step)
        out.append((msc, PRICE + i * 0.01, PRICE + 0.3 + i * 0.01, 0.0, float(i + 1), 0, 0.0))
    return out


def tick(msc: int, volume: float):
    return (msc, PRICE, PRICE + 0.3, 0.0, volume, 0, 0.0)


class IngestModel:
    """Python twin of IngestTicks() and PushTick() in LiveShmPublisher.mq5."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.rows = []              # (seq, time_msc, bid, ask, last, volume, flags, volume_real), oldest first
        self.total = 0              # g_tickTotal
        self.last_msc = 0           # g_lastMsc
        self.stored_at_last = 0     # g_storedAtLast

    def _push(self, t) -> None:
        self.total += 1
        self.rows.append((self.total,) + tuple(t))
        del self.rows[: -self.capacity]

    def ingest(self, history: FakeHistory, now_ms: int, max_count: int = 1000, passes: int = 20) -> bool:
        added = False
        for _ in range(passes):
            start = now_ms - 60_000
            from_msc = self.last_msc if self.last_msc > 0 else start
            batch = history.copy_ticks(from_msc, max_count)
            if not batch:
                break
            skip = self.stored_at_last
            for t in batch:
                msc = t[0]
                if msc < self.last_msc:
                    continue
                if msc == self.last_msc and skip > 0:
                    skip -= 1
                    continue
                if msc != self.last_msc:
                    self.last_msc = msc
                    self.stored_at_last = 0
                    skip = 0
                self.stored_at_last += 1
                self._push(t)
                added = True
            if len(batch) < max_count:
                break
        return added

    def volumes(self) -> list[float]:
        return [row[5] for row in self.rows]


def expected_last(total: int, capacity: int) -> list[float]:
    """Volumes of the newest min(total, capacity) ticks when ticks 1..total were stored in order."""
    kept = min(total, capacity)
    return [float(v) for v in range(total - kept + 1, total + 1)]


class IngestTests(unittest.TestCase):
    def test_every_tick_is_stored_once_and_the_newest_20_are_kept(self):
        history = FakeHistory(numbered_ticks(30))
        history.reveal(30)
        model = IngestModel(20)
        self.assertTrue(model.ingest(history, NOW))
        self.assertEqual(model.total, 30)
        self.assertEqual(model.volumes(), expected_last(30, 20))
        self.assertFalse(model.ingest(history, NOW))           # nothing new, nothing changes
        self.assertEqual(model.volumes(), expected_last(30, 20))

    def test_same_millisecond_ticks_are_not_stored_twice(self):
        history = FakeHistory([tick(1000, 1.0), tick(1000, 2.0), tick(1000, 3.0)])
        history.reveal(3)
        model = IngestModel(20)
        model.ingest(history, NOW)
        history.all += [tick(1000, 4.0), tick(1000, 5.0), tick(1001, 6.0)]
        history.reveal(3)
        model.ingest(history, NOW)
        self.assertEqual(model.total, 6)
        self.assertEqual(model.volumes(), [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])

    def test_burst_is_drained_in_batches_of_1000(self):
        history = FakeHistory(numbered_ticks(2500, max_step=1))
        history.reveal(2500)
        model = IngestModel(20)
        self.assertTrue(model.ingest(history, NOW))
        self.assertEqual(model.total, 2500)
        self.assertEqual(model.volumes(), expected_last(2500, 20))

    def test_quiet_market_then_ticks(self):
        history = FakeHistory([])
        model = IngestModel(20)
        self.assertFalse(model.ingest(history, NOW))
        history.all = numbered_ticks(3)
        history.reveal(3)
        self.assertTrue(model.ingest(history, NOW))
        self.assertEqual(model.volumes(), [1.0, 2.0, 3.0])

    def test_ticks_older_than_one_minute_are_not_taken_at_start(self):
        history = FakeHistory([tick(1000, 1.0), tick(100_000, 2.0)])
        history.reveal(2)
        model = IngestModel(20)
        model.ingest(history, now_ms=110_000)                 # the first call starts at 50 000 ms
        self.assertEqual(model.volumes(), [2.0])

    def test_skip_count_resets_when_older_ticks_were_pruned(self):
        history = FakeHistory([tick(5000, 1.0), tick(5000, 2.0)])
        history.reveal(2)
        model = IngestModel(20)
        model.ingest(history, NOW)
        self.assertEqual(model.total, 2)
        history.all = [tick(6000, 3.0), tick(6000, 4.0), tick(6000, 5.0)]   # the 5000 ms ticks are gone
        history.visible = 0
        history.reveal(3)
        model.ingest(history, NOW)
        self.assertEqual(model.total, 5)
        self.assertEqual(model.volumes(), [1.0, 2.0, 3.0, 4.0, 5.0])

    def test_random_histories_are_stored_in_order_without_gaps_or_repeats(self):
        for seed in range(150):
            rnd = random.Random(seed)
            n = rnd.randint(1, 300)
            history = FakeHistory(numbered_ticks(n, rnd=rnd, max_step=rnd.choice([0, 1, 3])))
            model = IngestModel(rnd.choice([1, 5, 20]))
            while history.visible < n:
                history.reveal(rnd.randint(1, 40))
                model.ingest(history, NOW, max_count=rnd.choice([2, 3, 7, 1000]))
                self.assertLessEqual(model.total, history.visible)
                self.assertEqual(model.volumes(), expected_last(model.total, model.capacity), f"seed {seed}")
            while model.total < n:
                model.ingest(history, NOW, max_count=1000)
            self.assertEqual(model.volumes(), expected_last(n, model.capacity), f"seed {seed}")


if __name__ == "__main__":
    unittest.main()
