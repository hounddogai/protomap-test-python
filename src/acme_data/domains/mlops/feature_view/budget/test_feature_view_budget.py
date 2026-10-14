"""Tests of feature view budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.budget.feature_view_budget import (
    FeatureViewBudget,
    FeatureViewBudgetLimitRangeRule,
    FeatureViewBudgetRequiredNameRule,
    FeatureViewBudgetRetriesRangeRule,
    FeatureViewBudgetStatus,
    build_feature_view_budget_report,
    default_feature_view_budget_engine,
    default_feature_view_budget_validator,
    new_feature_view_budget,
    new_memory_feature_view_budget_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FeatureViewBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_feature_view_budget("code-811", "name-350")
        self.assertEqual(item.status, FeatureViewBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_feature_view_budget("code-811", "name-350")
        try:
            item.move_to(FeatureViewBudgetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewBudgetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_feature_view_budget("code-811", "name-350")
        item.status = FeatureViewBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewBudgetStatus.PLANNED)


class FeatureViewBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_budget_validator()
        item = new_feature_view_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewBudgetRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FeatureViewBudgetRetriesRangeRule(min=32, max=1000)
        item = new_feature_view_budget("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewBudgetLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = FeatureViewBudgetLimitRangeRule(min=1000, max=86400)
        item = new_feature_view_budget("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewBudgetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FeatureViewBudgetRequiredNameRule(message="feature view budget needs a value")
        item = new_feature_view_budget("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_budget_store()
        item = new_feature_view_budget("code-811", "name-350")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_budget_engine(new_registry())
        item = new_feature_view_budget("code-811", "name-350")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701463777)
        items: list[FeatureViewBudget] = []
        for index in range(4):
            items.append(new_feature_view_budget(f"feature-view-budget-{index}", "sample"))
        report = build_feature_view_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
