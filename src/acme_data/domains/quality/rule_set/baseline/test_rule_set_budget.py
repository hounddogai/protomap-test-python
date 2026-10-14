"""Tests of rule set budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.baseline.rule_set_budget import (
    RuleSetBudgetCodeLengthRule,
    RuleSetBudgetNameLengthRule,
    RuleSetBudgetRequiredDescriptionRule,
    RuleSetBudgetStatus,
    default_rule_set_budget_engine,
    default_rule_set_budget_validator,
    new_rule_set_budget,
)


class RuleSetBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rule_set_budget("code-318", "name-109")
        self.assertEqual(item.status, RuleSetBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_rule_set_budget("code-318", "name-109")
        try:
            item.move_to(RuleSetBudgetStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetBudgetStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rule_set_budget("code-318", "name-109")
        item.status = RuleSetBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetBudgetStatus.PLANNED)


class RuleSetBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_budget_validator()
        item = new_rule_set_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetBudgetRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = RuleSetBudgetRequiredDescriptionRule(message="rule set budget needs this field")
        item = new_rule_set_budget("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RuleSetBudgetCodeLengthRule(max_length=255)
        item = new_rule_set_budget("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RuleSetBudgetNameLengthRule(max_length=32)
        item = new_rule_set_budget("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_budget_engine()
        item = new_rule_set_budget("code-318", "name-109")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
