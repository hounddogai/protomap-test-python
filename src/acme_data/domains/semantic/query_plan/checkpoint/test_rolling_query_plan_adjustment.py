"""Tests of rolling query plan adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.checkpoint.rolling_query_plan_adjustment import (
    RollingQueryPlanAdjustmentStatus,
    new_memory_rolling_query_plan_adjustment_store,
    new_rolling_query_plan_adjustment,
    to_rolling_query_plan_adjustment_view,
    to_rolling_query_plan_adjustment_views,
)


class RollingQueryPlanAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_query_plan_adjustment("code-150", "name-955")
        self.assertEqual(item.status, RollingQueryPlanAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_query_plan_adjustment("code-150", "name-955")
        try:
            item.move_to(RollingQueryPlanAdjustmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingQueryPlanAdjustmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_query_plan_adjustment("code-150", "name-955")
        item.status = RollingQueryPlanAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingQueryPlanAdjustmentStatus.NEW)


class MemoryRollingQueryPlanAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_query_plan_adjustment_store()
        item = new_rolling_query_plan_adjustment("code-150", "name-955")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingQueryPlanAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_query_plan_adjustment("code-150", "name-955")
        view = to_rolling_query_plan_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_query_plan_adjustment_views([item, item])), 2, "views")
