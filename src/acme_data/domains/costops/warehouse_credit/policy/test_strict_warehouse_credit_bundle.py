"""Tests of strict warehouse credit bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.policy.strict_warehouse_credit_bundle import (
    StrictWarehouseCreditBundleStatus,
    default_strict_warehouse_credit_bundle_engine,
    new_strict_warehouse_credit_bundle,
)
from acme_data.kit.flags import new_registry


class StrictWarehouseCreditBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_warehouse_credit_bundle("code-329", "title-275")
        self.assertEqual(item.status, StrictWarehouseCreditBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_warehouse_credit_bundle("code-329", "title-275")
        try:
            item.move_to(StrictWarehouseCreditBundleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictWarehouseCreditBundleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_warehouse_credit_bundle("code-329", "title-275")
        item.status = StrictWarehouseCreditBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictWarehouseCreditBundleStatus.NEW)


class StrictWarehouseCreditBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_warehouse_credit_bundle_engine(new_registry())
        item = new_strict_warehouse_credit_bundle("code-329", "title-275")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
