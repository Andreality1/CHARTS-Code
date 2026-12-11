"""Tests for speed_check.py: the summary of the measured delays. The measurement itself needs a running feeder.

Run from the python folder:  python -m unittest -v
"""

from __future__ import annotations

import unittest

from speed_check import summarize


class SummaryTests(unittest.TestCase):
    def test_median_and_percentiles_of_known_values(self):
        s = summarize([float(v) for v in range(1, 11)])          # 1 .. 10
        self.assertEqual(s["median"], 5.5)
        self.assertEqual(s["p90"], 9.0)
        self.assertEqual(s["p99"], 10.0)
        self.assertEqual(s["max"], 10.0)

    def test_the_input_order_does_not_matter(self):
        self.assertEqual(summarize([3.0, 1.0, 2.0])["median"], 2.0)

    def test_no_measurements_gives_no_numbers(self):
        self.assertEqual(summarize([]), {"median": None, "p90": None, "p99": None, "max": None})


if __name__ == "__main__":
    unittest.main()
