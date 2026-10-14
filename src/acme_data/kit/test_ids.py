"""Tests of ids."""

from __future__ import annotations

import unittest

from acme_data.kit.ids import is_reference, new_id


class IdsTests(unittest.TestCase):
    def test_pads_sequence_numbers(self) -> None:
        self.assertEqual(new_id("inv", 42), "INV-000042", "id")
        self.assertTrue(is_reference("INV-000042", "inv"), "reference")
