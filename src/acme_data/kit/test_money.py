"""Tests of money."""

from __future__ import annotations

import unittest

from acme_data.kit.money import of


class MoneyTests(unittest.TestCase):
    def test_splits_without_losing_a_cent(self) -> None:
        total = of(1001, "usd")
        shares = total.split(3)
        self.assertEqual(len(shares), 3, "shares")
        self.assertEqual(shares[0].units, 334, "first share")
        self.assertEqual(total.currency, "USD", "currency")

    def test_refuses_to_mix_currencies(self) -> None:
        euros = of(100, "EUR")
        with self.assertRaises(ValueError):
            euros.plus(of(5, "USD"))
