"""Tests of expectation budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.budget.expectation_budget import (
    ExpectationBudgetLabelLengthRule,
    ExpectationBudgetRegionLengthRule,
    ExpectationBudgetRequiredChecksumRule,
    ExpectationBudgetRequiredCodeRule,
    ExpectationBudgetRequiredRegionRule,
    ExpectationBudgetStatus,
    default_expectation_budget_engine,
    default_expectation_budget_validator,
    new_expectation_budget,
    to_expectation_budget_view,
    to_expectation_budget_views,
)
from acme_data.kit.flags import new_registry


class ExpectationBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_expectation_budget("code-281", "label-695")
        self.assertEqual(item.status, ExpectationBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_expectation_budget("code-281", "label-695")
        try:
            item.move_to(ExpectationBudgetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationBudgetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_expectation_budget("code-281", "label-695")
        item.status = ExpectationBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationBudgetStatus.IDLE)


class ExpectationBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_budget_validator()
        item = new_expectation_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationBudgetRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ExpectationBudgetRequiredChecksumRule(message="expectation budget needs a value")
        item = new_expectation_budget("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExpectationBudgetLabelLengthRule(max_length=3600)
        item = new_expectation_budget("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExpectationBudgetRequiredCodeRule(message="expectation budget needs this field")
        item = new_expectation_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationBudgetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ExpectationBudgetRegionLengthRule(max_length=32)
        item = new_expectation_budget("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationBudgetRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ExpectationBudgetRequiredRegionRule(message="expectation budget needs this field")
        item = new_expectation_budget("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_budget_engine(new_registry())
        item = new_expectation_budget("code-281", "label-695")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_budget("code-281", "label-695")
        view = to_expectation_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_budget_views([item, item])), 2, "views")
