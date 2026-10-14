"""Tests of regional classification plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.legacy_classification_preference.regional_classification_plan import (
    RegionalClassificationPlanStatus,
    default_regional_classification_plan_engine,
    new_memory_regional_classification_plan_store,
    new_regional_classification_plan,
    to_regional_classification_plan_view,
    to_regional_classification_plan_views,
)


class RegionalClassificationPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_classification_plan("code-398", "title-352")
        self.assertEqual(item.status, RegionalClassificationPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_classification_plan("code-398", "title-352")
        try:
            item.move_to(RegionalClassificationPlanStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalClassificationPlanStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_classification_plan("code-398", "title-352")
        item.status = RegionalClassificationPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalClassificationPlanStatus.PROPOSED)


class MemoryRegionalClassificationPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_classification_plan_store()
        item = new_regional_classification_plan("code-398", "title-352")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalClassificationPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_classification_plan_engine()
        item = new_regional_classification_plan("code-398", "title-352")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalClassificationPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_classification_plan("code-398", "title-352")
        view = to_regional_classification_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_classification_plan_views([item, item])), 2, "views")
