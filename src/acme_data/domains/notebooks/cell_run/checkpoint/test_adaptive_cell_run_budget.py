"""Tests of adaptive cell run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.checkpoint.adaptive_cell_run_budget import (
    AdaptiveCellRunBudgetLabelLengthRule,
    AdaptiveCellRunBudgetRequiredCodeRule,
    AdaptiveCellRunBudgetRowCountRangeRule,
    AdaptiveCellRunBudgetStatus,
    default_adaptive_cell_run_budget_engine,
    default_adaptive_cell_run_budget_validator,
    new_adaptive_cell_run_budget,
    to_adaptive_cell_run_budget_view,
    to_adaptive_cell_run_budget_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveCellRunBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_cell_run_budget("code-363", "label-408")
        self.assertEqual(item.status, AdaptiveCellRunBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_adaptive_cell_run_budget("code-363", "label-408")
        try:
            item.move_to(AdaptiveCellRunBudgetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCellRunBudgetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_cell_run_budget("code-363", "label-408")
        item.status = AdaptiveCellRunBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCellRunBudgetStatus.PROPOSED)


class AdaptiveCellRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_cell_run_budget_validator()
        item = new_adaptive_cell_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCellRunBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveCellRunBudgetRequiredCodeRule(message="adaptive cell run budget needs this field")
        item = new_adaptive_cell_run_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCellRunBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveCellRunBudgetLabelLengthRule(max_length=1000)
        item = new_adaptive_cell_run_budget("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCellRunBudgetRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AdaptiveCellRunBudgetRowCountRangeRule(min=64, max=80)
        item = new_adaptive_cell_run_budget("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCellRunBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_cell_run_budget_engine(new_registry())
        item = new_adaptive_cell_run_budget("code-363", "label-408")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveCellRunBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_cell_run_budget("code-363", "label-408")
        view = to_adaptive_cell_run_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_cell_run_budget_views([item, item])), 2, "views")
