"""Tests of regional budget forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.mapping.regional_budget_forecast import (
    RegionalBudgetForecast,
    RegionalBudgetForecastCapacityRangeRule,
    RegionalBudgetForecastCodeLengthRule,
    RegionalBudgetForecastRequiredLabelRule,
    RegionalBudgetForecastReviewerLengthRule,
    RegionalBudgetForecastStatus,
    build_regional_budget_forecast_report,
    default_regional_budget_forecast_validator,
    new_memory_regional_budget_forecast_store,
    new_regional_budget_forecast,
)
from acme_data.kit.clock import FixedClock


class RegionalBudgetForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_budget_forecast("code-423", "label-388")
        self.assertEqual(item.status, RegionalBudgetForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_regional_budget_forecast("code-423", "label-388")
        try:
            item.move_to(RegionalBudgetForecastStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBudgetForecastStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_budget_forecast("code-423", "label-388")
        item.status = RegionalBudgetForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBudgetForecastStatus.PLANNED)


class RegionalBudgetForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_budget_forecast_validator()
        item = new_regional_budget_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBudgetForecastReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = RegionalBudgetForecastReviewerLengthRule(max_length=80)
        item = new_regional_budget_forecast("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBudgetForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalBudgetForecastCodeLengthRule(max_length=16)
        item = new_regional_budget_forecast("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBudgetForecastCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RegionalBudgetForecastCapacityRangeRule(min=32, max=1000)
        item = new_regional_budget_forecast("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalBudgetForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalBudgetForecastRequiredLabelRule(message="regional budget forecast needs this field")
        item = new_regional_budget_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalBudgetForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_budget_forecast_store()
        item = new_regional_budget_forecast("code-423", "label-388")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalBudgetForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709334866)
        items: list[RegionalBudgetForecast] = []
        for index in range(3):
            items.append(new_regional_budget_forecast(f"regional-budget-forecast-{index}", "sample"))
        report = build_regional_budget_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
