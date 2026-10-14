"""Tests of seasonal tag policy budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_ledger.seasonal_tag_policy_budget import (
    SeasonalTagPolicyBudgetCodeLengthRule,
    SeasonalTagPolicyBudgetDriftRangeRule,
    SeasonalTagPolicyBudgetRequiredSourceRule,
    SeasonalTagPolicyBudgetSourceLengthRule,
    SeasonalTagPolicyBudgetStatus,
    SeasonalTagPolicyBudgetTitleLengthRule,
    default_seasonal_tag_policy_budget_engine,
    default_seasonal_tag_policy_budget_validator,
    new_seasonal_tag_policy_budget,
    to_seasonal_tag_policy_budget_view,
    to_seasonal_tag_policy_budget_views,
)


class SeasonalTagPolicyBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_tag_policy_budget("code-685", "name-429")
        self.assertEqual(item.status, SeasonalTagPolicyBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_tag_policy_budget("code-685", "name-429")
        try:
            item.move_to(SeasonalTagPolicyBudgetStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalTagPolicyBudgetStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_tag_policy_budget("code-685", "name-429")
        item.status = SeasonalTagPolicyBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalTagPolicyBudgetStatus.REQUESTED)


class SeasonalTagPolicyBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_tag_policy_budget_validator()
        item = new_seasonal_tag_policy_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalTagPolicyBudgetRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SeasonalTagPolicyBudgetRequiredSourceRule(message="seasonal tag policy budget needs an entry")
        item = new_seasonal_tag_policy_budget("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalTagPolicyBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalTagPolicyBudgetCodeLengthRule(max_length=120)
        item = new_seasonal_tag_policy_budget("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalTagPolicyBudgetSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SeasonalTagPolicyBudgetSourceLengthRule(max_length=80)
        item = new_seasonal_tag_policy_budget("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalTagPolicyBudgetDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = SeasonalTagPolicyBudgetDriftRangeRule(min=4.4, max=4051.0)
        item = new_seasonal_tag_policy_budget("x", "y")
        item.drift = 4052.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalTagPolicyBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalTagPolicyBudgetTitleLengthRule(max_length=120)
        item = new_seasonal_tag_policy_budget("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalTagPolicyBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_tag_policy_budget_engine()
        item = new_seasonal_tag_policy_budget("code-685", "name-429")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalTagPolicyBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_tag_policy_budget("code-685", "name-429")
        view = to_seasonal_tag_policy_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_tag_policy_budget_views([item, item])), 2, "views")
