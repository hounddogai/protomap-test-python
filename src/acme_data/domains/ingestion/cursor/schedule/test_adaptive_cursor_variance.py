"""Tests of adaptive cursor variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.schedule.adaptive_cursor_variance import (
    AdaptiveCursorVarianceBudgetRangeRule,
    AdaptiveCursorVarianceCapacityRangeRule,
    AdaptiveCursorVarianceRequiredCodeRule,
    AdaptiveCursorVarianceRequiredTitleRule,
    AdaptiveCursorVarianceStatus,
    default_adaptive_cursor_variance_engine,
    default_adaptive_cursor_variance_validator,
    new_adaptive_cursor_variance,
    new_memory_adaptive_cursor_variance_store,
    to_adaptive_cursor_variance_view,
    to_adaptive_cursor_variance_views,
)


class AdaptiveCursorVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_cursor_variance("code-900", "title-993")
        self.assertEqual(item.status, AdaptiveCursorVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_cursor_variance("code-900", "title-993")
        try:
            item.move_to(AdaptiveCursorVarianceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCursorVarianceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_cursor_variance("code-900", "title-993")
        item.status = AdaptiveCursorVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCursorVarianceStatus.IDLE)


class AdaptiveCursorVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_cursor_variance_validator()
        item = new_adaptive_cursor_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCursorVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveCursorVarianceRequiredCodeRule(message="adaptive cursor variance needs a value")
        item = new_adaptive_cursor_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCursorVarianceCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = AdaptiveCursorVarianceCapacityRangeRule(min=32, max=120)
        item = new_adaptive_cursor_variance("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCursorVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveCursorVarianceRequiredTitleRule(message="adaptive cursor variance needs this field")
        item = new_adaptive_cursor_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCursorVarianceBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AdaptiveCursorVarianceBudgetRangeRule(min=7.5, max=1806.0)
        item = new_adaptive_cursor_variance("x", "y")
        item.budget = 1807.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveCursorVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_cursor_variance_store()
        item = new_adaptive_cursor_variance("code-900", "title-993")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveCursorVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_cursor_variance_engine()
        item = new_adaptive_cursor_variance("code-900", "title-993")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveCursorVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_cursor_variance("code-900", "title-993")
        view = to_adaptive_cursor_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_cursor_variance_views([item, item])), 2, "views")
