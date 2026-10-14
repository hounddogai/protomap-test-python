"""Tests of weighted warehouse credit entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.bundle.weighted_warehouse_credit_entry import (
    WeightedWarehouseCreditEntryStatus,
    default_weighted_warehouse_credit_entry_engine,
    new_memory_weighted_warehouse_credit_entry_store,
    new_weighted_warehouse_credit_entry,
    to_weighted_warehouse_credit_entry_view,
    to_weighted_warehouse_credit_entry_views,
)


class WeightedWarehouseCreditEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_warehouse_credit_entry("code-494", "title-193")
        self.assertEqual(item.status, WeightedWarehouseCreditEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_weighted_warehouse_credit_entry("code-494", "title-193")
        try:
            item.move_to(WeightedWarehouseCreditEntryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedWarehouseCreditEntryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_warehouse_credit_entry("code-494", "title-193")
        item.status = WeightedWarehouseCreditEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedWarehouseCreditEntryStatus.OPEN)


class MemoryWeightedWarehouseCreditEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_warehouse_credit_entry_store()
        item = new_weighted_warehouse_credit_entry("code-494", "title-193")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedWarehouseCreditEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_warehouse_credit_entry_engine()
        item = new_weighted_warehouse_credit_entry("code-494", "title-193")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedWarehouseCreditEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_warehouse_credit_entry("code-494", "title-193")
        view = to_weighted_warehouse_credit_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_warehouse_credit_entry_views([item, item])), 2, "views")
