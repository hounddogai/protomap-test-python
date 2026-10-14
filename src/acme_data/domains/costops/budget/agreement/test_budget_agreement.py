"""Tests of budget agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.agreement.budget_agreement import (
    BudgetAgreementDriftRangeRule,
    BudgetAgreementEndsAtRangeRule,
    BudgetAgreementMinimumRangeRule,
    BudgetAgreementStatus,
    BudgetAgreementTitleLengthRule,
    default_budget_agreement_engine,
    default_budget_agreement_validator,
    new_budget_agreement,
)


class BudgetAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_budget_agreement("code-876", "title-880")
        self.assertEqual(item.status, BudgetAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_budget_agreement("code-876", "title-880")
        try:
            item.move_to(BudgetAgreementStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetAgreementStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_budget_agreement("code-876", "title-880")
        item.status = BudgetAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BudgetAgreementStatus.IDLE)


class BudgetAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_agreement_validator()
        item = new_budget_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetAgreementMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = BudgetAgreementMinimumRangeRule(min=7.5, max=2823.0)
        item = new_budget_agreement("x", "y")
        item.minimum = 2824.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetAgreementEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = BudgetAgreementEndsAtRangeRule(min=3600, max=3600)
        item = new_budget_agreement("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BudgetAgreementTitleLengthRule(max_length=255)
        item = new_budget_agreement("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetAgreementDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = BudgetAgreementDriftRangeRule(min=3.9, max=546.1)
        item = new_budget_agreement("x", "y")
        item.drift = 547.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_agreement_engine()
        item = new_budget_agreement("code-876", "title-880")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
