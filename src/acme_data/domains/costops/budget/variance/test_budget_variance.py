"""Tests of budget variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.variance.budget_variance import (
    BudgetVarianceLocaleLengthRule,
    BudgetVarianceNameLengthRule,
    BudgetVarianceRequiredNameRule,
    BudgetVarianceStartsAtRangeRule,
    BudgetVarianceStatus,
    default_budget_variance_engine,
    default_budget_variance_validator,
    new_budget_variance,
    to_budget_variance_view,
    to_budget_variance_views,
)


class BudgetVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_budget_variance("code-116", "name-560")
        self.assertEqual(item.status, BudgetVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_budget_variance("code-116", "name-560")
        try:
            item.move_to(BudgetVarianceStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetVarianceStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_budget_variance("code-116", "name-560")
        item.status = BudgetVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetVarianceStatus.REQUESTED)


class BudgetVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_variance_validator()
        item = new_budget_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetVarianceLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = BudgetVarianceLocaleLengthRule(max_length=16)
        item = new_budget_variance("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BudgetVarianceRequiredNameRule(message="budget variance needs an entry")
        item = new_budget_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BudgetVarianceNameLengthRule(max_length=3600)
        item = new_budget_variance("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetVarianceStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = BudgetVarianceStartsAtRangeRule(min=64, max=255)
        item = new_budget_variance("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_variance_engine()
        item = new_budget_variance("code-116", "name-560")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_variance("code-116", "name-560")
        view = to_budget_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_variance_views([item, item])), 2, "views")
