"""Tests of variant adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.seasonal_variant_record.variant_adjustment import (
    VariantAdjustmentStatus,
    default_variant_adjustment_engine,
    new_variant_adjustment,
)
from acme_data.kit.flags import new_registry


class VariantAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_variant_adjustment("code-752", "title-419")
        self.assertEqual(item.status, VariantAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_variant_adjustment("code-752", "title-419")
        try:
            item.move_to(VariantAdjustmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantAdjustmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_variant_adjustment("code-752", "title-419")
        item.status = VariantAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(VariantAdjustmentStatus.PLANNED)


class VariantAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_adjustment_engine(new_registry())
        item = new_variant_adjustment("code-752", "title-419")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
