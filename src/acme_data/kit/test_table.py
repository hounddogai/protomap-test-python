"""Tests of table."""

from __future__ import annotations

import unittest

from acme_data.kit.table import new_table


class TableTests(unittest.TestCase):
    def test_rejects_rows_of_the_wrong_width(self) -> None:
        grid = new_table("Totals", ["region", "total"])
        with self.assertRaises(ValueError):
            grid.add_row(["north"])
        try:
            grid.add_row(["north", "12"])
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(grid.csv(), "region,total\nnorth,12", "csv")
