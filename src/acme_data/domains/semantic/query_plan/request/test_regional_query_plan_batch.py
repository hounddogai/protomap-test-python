"""Tests of regional query plan batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.request.regional_query_plan_batch import (
    RegionalQueryPlanBatchStatus,
    new_memory_regional_query_plan_batch_store,
    new_regional_query_plan_batch,
    to_regional_query_plan_batch_view,
    to_regional_query_plan_batch_views,
)


class RegionalQueryPlanBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_query_plan_batch("code-31", "title-929")
        self.assertEqual(item.status, RegionalQueryPlanBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_regional_query_plan_batch("code-31", "title-929")
        try:
            item.move_to(RegionalQueryPlanBatchStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQueryPlanBatchStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_query_plan_batch("code-31", "title-929")
        item.status = RegionalQueryPlanBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQueryPlanBatchStatus.PLANNED)


class MemoryRegionalQueryPlanBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_query_plan_batch_store()
        item = new_regional_query_plan_batch("code-31", "title-929")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalQueryPlanBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_query_plan_batch("code-31", "title-929")
        view = to_regional_query_plan_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_query_plan_batch_views([item, item])), 2, "views")
