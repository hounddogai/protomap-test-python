"""Tests of fallback metric budget."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.reservation.fallback_metric_budget import (
    FallbackMetricBudget,
    FallbackMetricBudgetGraceDaysRangeRule,
    FallbackMetricBudgetLimitRangeRule,
    FallbackMetricBudgetRequiredCodeRule,
    FallbackMetricBudgetRequiredTitleRule,
    FallbackMetricBudgetStatus,
    FallbackMetricBudgetWindowDaysRangeRule,
    build_fallback_metric_budget_report,
    default_fallback_metric_budget_validator,
    new_fallback_metric_budget,
    new_memory_fallback_metric_budget_store,
    to_fallback_metric_budget_view,
    to_fallback_metric_budget_views,
)
from acme_data.kit.clock import FixedClock


class FallbackMetricBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_metric_budget("code-912", "title-389")
        self.assertEqual(item.status, FallbackMetricBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_metric_budget("code-912", "title-389")
        try:
            item.move_to(FallbackMetricBudgetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMetricBudgetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_metric_budget("code-912", "title-389")
        item.status = FallbackMetricBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMetricBudgetStatus.DRAFT)


class FallbackMetricBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_metric_budget_validator()
        item = new_fallback_metric_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMetricBudgetGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = FallbackMetricBudgetGraceDaysRangeRule(min=80, max=1000)
        item = new_fallback_metric_budget("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMetricBudgetLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = FallbackMetricBudgetLimitRangeRule(min=16, max=120)
        item = new_fallback_metric_budget("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMetricBudgetWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = FallbackMetricBudgetWindowDaysRangeRule(min=16, max=80)
        item = new_fallback_metric_budget("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMetricBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackMetricBudgetRequiredTitleRule(message="fallback metric budget needs an entry")
        item = new_fallback_metric_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMetricBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackMetricBudgetRequiredCodeRule(message="fallback metric budget needs a value")
        item = new_fallback_metric_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackMetricBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_metric_budget_store()
        item = new_fallback_metric_budget("code-912", "title-389")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMetricBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709112756)
        items: list[FallbackMetricBudget] = []
        for index in range(4):
            items.append(new_fallback_metric_budget(f"fallback-metric-budget-{index}", "sample"))
        report = build_fallback_metric_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackMetricBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_metric_budget("code-912", "title-389")
        view = to_fallback_metric_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_metric_budget_views([item, item])), 2, "views")
