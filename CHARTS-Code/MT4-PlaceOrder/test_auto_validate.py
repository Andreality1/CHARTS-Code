import os
import random
import tempfile
import unittest

import validate_auto as V


class ValidatorTests(unittest.TestCase):
    def write_files(self, folder, tamper=0.0, skip=False):
        rnd = random.Random(7)
        closes = [2000.0]
        for _ in range(299):
            closes.append(closes[-1] + rnd.uniform(-3, 3))
        highs = [c + rnd.uniform(0, 2) for c in closes]
        lows = [c - rnd.uniform(0, 2) for c in closes]
        times = [1795000000 + 3600 * i for i in range(len(closes))]
        with open(os.path.join(folder, "auto_bars.csv"), "w", encoding="ascii", newline="") as f:
            f.write("bar_server_time,high,low,close\r\n")
            for t, h, l, c in zip(times, highs, lows, closes):
                f.write(f"{t},{h:.8f},{l:.8f},{c:.8f}\r\n")
        fast, slow = V.ema(closes, V.FAST), V.ema(closes, V.SLOW)
        atr = V.atr_wilder(highs, lows, closes, V.ATR_LEN)
        i = len(closes) - 1
        up = fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]
        down = fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]
        cross = "UP" if up else "DOWN" if down else "NONE"
        action = "SKIP_HISTORY" if skip else "NONE"
        with open(os.path.join(folder, "auto_log.csv"), "w", encoding="ascii", newline="") as f:
            f.write("logged_gmt,bar_server_time,close,ema_fast,ema_slow,atr,cross,action,ticket,price,stop,note\r\n")
            f.write(f"0,{times[i]},{closes[i]:.8f},{fast[i] + tamper:.8f},{slow[i]:.8f},"
                    f"{atr[i]:.8f},{cross},{action},0,0.00000000,0.00000000,\r\n")

    def test_matching_bar_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            self.write_files(folder)
            self.assertEqual(V.check(folder), 0)

    def test_mismatch_is_caught(self):
        with tempfile.TemporaryDirectory() as folder:
            self.write_files(folder, tamper=0.01)
            self.assertEqual(V.check(folder), 1)

    def test_skipped_bar_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            self.write_files(folder, skip=True)
            self.assertEqual(V.check(folder), 2)


if __name__ == "__main__":
    unittest.main()
