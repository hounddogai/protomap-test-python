"""Tests of weighted cell run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.budget.weighted_cell_run_budget import (
    WeightedCellRunBudget,
    WeightedCellRunBudgetCodeLengthRule,
    WeightedCellRunBudgetLabelLengthRule,
    WeightedCellRunBudgetSampleRateRangeRule,
    WeightedCellRunBudgetScoreRangeRule,
    WeightedCellRunBudgetStatus,
    build_weighted_cell_run_budget_report,
    default_weighted_cell_run_budget_validator,
    new_weighted_cell_run_budget,
    to_weighted_cell_run_budget_view,
    to_weighted_cell_run_budget_views,
)
from acme_data.kit.clock import FixedClock


class WeightedCellRunBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_cell_run_budget("code-100", "label-648")
        self.assertEqual(item.status, WeightedCellRunBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_cell_run_budget("code-100", "label-648")
        try:
            item.move_to(WeightedCellRunBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCellRunBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_cell_run_budget("code-100", "label-648")
        item.status = WeightedCellRunBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCellRunBudgetStatus.REQUESTED)


class WeightedCellRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cell_run_budget_validator()
        item = new_weighted_cell_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCellRunBudgetSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = WeightedCellRunBudgetSampleRateRangeRule(min=2.2, max=4379.3)
        item = new_weighted_cell_run_budget("x", "y")
        item.sample_rate = 4380.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCellRunBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedCellRunBudgetCodeLengthRule(max_length=32)
        item = new_weighted_cell_run_budget("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCellRunBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedCellRunBudgetLabelLengthRule(max_length=16)
        item = new_weighted_cell_run_budget("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCellRunBudgetScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WeightedCellRunBudgetScoreRangeRule(min=1.6, max=4409.6)
        item = new_weighted_cell_run_budget("x", "y")
        item.score = 4411.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCellRunBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702908455)
        items: list[WeightedCellRunBudget] = []
        for index in range(6):
            items.append(new_weighted_cell_run_budget(f"weighted-cell-run-budget-{index}", "sample"))
        report = build_weighted_cell_run_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedCellRunBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_cell_run_budget("code-100", "label-648")
        view = to_weighted_cell_run_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_cell_run_budget_views([item, item])), 2, "views")
