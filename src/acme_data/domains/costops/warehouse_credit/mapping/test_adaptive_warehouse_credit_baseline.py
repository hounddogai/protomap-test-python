"""Tests of adaptive warehouse credit baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.mapping.adaptive_warehouse_credit_baseline import (
    AdaptiveWarehouseCreditBaselineStatus,
    default_adaptive_warehouse_credit_baseline_engine,
    new_adaptive_warehouse_credit_baseline,
    new_memory_adaptive_warehouse_credit_baseline_store,
    to_adaptive_warehouse_credit_baseline_view,
    to_adaptive_warehouse_credit_baseline_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveWarehouseCreditBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_warehouse_credit_baseline("code-976", "name-818")
        self.assertEqual(item.status, AdaptiveWarehouseCreditBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_warehouse_credit_baseline("code-976", "name-818")
        try:
            item.move_to(AdaptiveWarehouseCreditBaselineStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveWarehouseCreditBaselineStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_warehouse_credit_baseline("code-976", "name-818")
        item.status = AdaptiveWarehouseCreditBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveWarehouseCreditBaselineStatus.IDLE)


class MemoryAdaptiveWarehouseCreditBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_warehouse_credit_baseline_store()
        item = new_adaptive_warehouse_credit_baseline("code-976", "name-818")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveWarehouseCreditBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_warehouse_credit_baseline_engine(new_registry())
        item = new_adaptive_warehouse_credit_baseline("code-976", "name-818")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveWarehouseCreditBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_warehouse_credit_baseline("code-976", "name-818")
        view = to_adaptive_warehouse_credit_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_warehouse_credit_baseline_views([item, item])), 2, "views")
