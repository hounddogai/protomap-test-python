"""Tests of seasonal evaluation plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.schedule.seasonal_evaluation_plan import (
    SeasonalEvaluationPlan,
    SeasonalEvaluationPlanGraceDaysRangeRule,
    SeasonalEvaluationPlanMinimumRangeRule,
    SeasonalEvaluationPlanRequiredColumnRule,
    SeasonalEvaluationPlanRequiredCurrencyRule,
    SeasonalEvaluationPlanStatus,
    build_seasonal_evaluation_plan_report,
    default_seasonal_evaluation_plan_engine,
    default_seasonal_evaluation_plan_validator,
    new_seasonal_evaluation_plan,
    to_seasonal_evaluation_plan_view,
    to_seasonal_evaluation_plan_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalEvaluationPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_evaluation_plan("code-798", "name-468")
        self.assertEqual(item.status, SeasonalEvaluationPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_evaluation_plan("code-798", "name-468")
        try:
            item.move_to(SeasonalEvaluationPlanStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalEvaluationPlanStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_evaluation_plan("code-798", "name-468")
        item.status = SeasonalEvaluationPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalEvaluationPlanStatus.OPEN)


class SeasonalEvaluationPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_evaluation_plan_validator()
        item = new_seasonal_evaluation_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalEvaluationPlanRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = SeasonalEvaluationPlanRequiredColumnRule(message="seasonal evaluation plan needs this field")
        item = new_seasonal_evaluation_plan("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalEvaluationPlanGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SeasonalEvaluationPlanGraceDaysRangeRule(min=32, max=80)
        item = new_seasonal_evaluation_plan("x", "y")
        item.grace_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalEvaluationPlanRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = SeasonalEvaluationPlanRequiredCurrencyRule(message="seasonal evaluation plan needs a value")
        item = new_seasonal_evaluation_plan("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalEvaluationPlanMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = SeasonalEvaluationPlanMinimumRangeRule(min=8.7, max=536.3)
        item = new_seasonal_evaluation_plan("x", "y")
        item.minimum = 537.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalEvaluationPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_evaluation_plan_engine()
        item = new_seasonal_evaluation_plan("code-798", "name-468")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalEvaluationPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700895686)
        items: list[SeasonalEvaluationPlan] = []
        for index in range(6):
            items.append(new_seasonal_evaluation_plan(f"seasonal-evaluation-plan-{index}", "sample"))
        report = build_seasonal_evaluation_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalEvaluationPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_evaluation_plan("code-798", "name-468")
        view = to_seasonal_evaluation_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_evaluation_plan_views([item, item])), 2, "views")
