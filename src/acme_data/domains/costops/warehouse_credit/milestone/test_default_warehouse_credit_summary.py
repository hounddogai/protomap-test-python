"""Tests of default warehouse credit summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.milestone.default_warehouse_credit_summary import (
    DefaultWarehouseCreditSummaryStatus,
    default_default_warehouse_credit_summary_engine,
    new_default_warehouse_credit_summary,
    new_memory_default_warehouse_credit_summary_store,
)
from acme_data.kit.flags import new_registry


class DefaultWarehouseCreditSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_warehouse_credit_summary("code-342", "label-69")
        self.assertEqual(item.status, DefaultWarehouseCreditSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_warehouse_credit_summary("code-342", "label-69")
        try:
            item.move_to(DefaultWarehouseCreditSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultWarehouseCreditSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_warehouse_credit_summary("code-342", "label-69")
        item.status = DefaultWarehouseCreditSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultWarehouseCreditSummaryStatus.OPEN)


class MemoryDefaultWarehouseCreditSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_warehouse_credit_summary_store()
        item = new_default_warehouse_credit_summary("code-342", "label-69")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultWarehouseCreditSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_warehouse_credit_summary_engine(new_registry())
        item = new_default_warehouse_credit_summary("code-342", "label-69")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
