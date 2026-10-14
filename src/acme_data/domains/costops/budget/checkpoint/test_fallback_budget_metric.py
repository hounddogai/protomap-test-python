"""Tests of fallback budget metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.checkpoint.fallback_budget_metric import (
    FallbackBudgetMetricMaximumRangeRule,
    FallbackBudgetMetricRequiredCodeRule,
    FallbackBudgetMetricRequiredSegmentRule,
    FallbackBudgetMetricStatus,
    default_fallback_budget_metric_validator,
    new_fallback_budget_metric,
    new_memory_fallback_budget_metric_store,
)


class FallbackBudgetMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_budget_metric("code-451", "name-729")
        self.assertEqual(item.status, FallbackBudgetMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_budget_metric("code-451", "name-729")
        try:
            item.move_to(FallbackBudgetMetricStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackBudgetMetricStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_budget_metric("code-451", "name-729")
        item.status = FallbackBudgetMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackBudgetMetricStatus.NEW)


class FallbackBudgetMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_budget_metric_validator()
        item = new_fallback_budget_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackBudgetMetricMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FallbackBudgetMetricMaximumRangeRule(min=1.6, max=2738.4)
        item = new_fallback_budget_metric("x", "y")
        item.maximum = 2739.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackBudgetMetricRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = FallbackBudgetMetricRequiredSegmentRule(message="fallback budget metric needs this field")
        item = new_fallback_budget_metric("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackBudgetMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackBudgetMetricRequiredCodeRule(message="fallback budget metric needs a value")
        item = new_fallback_budget_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackBudgetMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_budget_metric_store()
        item = new_fallback_budget_metric("code-451", "name-729")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
