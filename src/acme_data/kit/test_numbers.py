"""Tests of numbers."""

from __future__ import annotations

import unittest

from acme_data.kit.numbers import clamp, mean, percent, percentile, weighted_mean


class NumbersTests(unittest.TestCase):
    def test_clamps_into_range(self) -> None:
        self.assertEqual(clamp(12, 0, 10), 10, "high")
        self.assertEqual(clamp(-3, 0, 10), 0, "low")
        self.assertEqual(percent(1.0, 4.0), 25.0, "percent")

    def test_finds_the_median_by_rank(self) -> None:
        self.assertEqual(percentile([5.0, 1.0, 3.0], 50.0), 3.0, "median")
        self.assertEqual(mean([]), 0.0, "empty mean")
        with self.assertRaises(ValueError):
            weighted_mean([1.0], [])
