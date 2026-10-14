"""Tests of tiered view plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.window.tiered_view_plan import (
    TieredViewPlanStatus,
    default_tiered_view_plan_engine,
    new_memory_tiered_view_plan_store,
    new_tiered_view_plan,
)


class TieredViewPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_view_plan("code-193", "title-253")
        self.assertEqual(item.status, TieredViewPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_tiered_view_plan("code-193", "title-253")
        try:
            item.move_to(TieredViewPlanStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredViewPlanStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_view_plan("code-193", "title-253")
        item.status = TieredViewPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredViewPlanStatus.OPEN)


class MemoryTieredViewPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_view_plan_store()
        item = new_tiered_view_plan("code-193", "title-253")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredViewPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_view_plan_engine()
        item = new_tiered_view_plan("code-193", "title-253")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
