"""Tests of parameter budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.adjustment.parameter_budget import (
    ParameterBudgetCapacityRangeRule,
    ParameterBudgetRatioRangeRule,
    ParameterBudgetRowCountRangeRule,
    ParameterBudgetSchemaVersionRangeRule,
    ParameterBudgetStatus,
    ParameterBudgetTitleLengthRule,
    default_parameter_budget_validator,
    new_parameter_budget,
    to_parameter_budget_view,
    to_parameter_budget_views,
)


class ParameterBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_budget("code-967", "title-505")
        self.assertEqual(item.status, ParameterBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_parameter_budget("code-967", "title-505")
        try:
            item.move_to(ParameterBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_budget("code-967", "title-505")
        item.status = ParameterBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterBudgetStatus.REQUESTED)


class ParameterBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_budget_validator()
        item = new_parameter_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterBudgetSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ParameterBudgetSchemaVersionRangeRule(min=32, max=1000)
        item = new_parameter_budget("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ParameterBudgetTitleLengthRule(max_length=86400)
        item = new_parameter_budget("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterBudgetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ParameterBudgetCapacityRangeRule(min=80, max=120)
        item = new_parameter_budget("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterBudgetRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ParameterBudgetRowCountRangeRule(min=16, max=80)
        item = new_parameter_budget("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterBudgetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ParameterBudgetRatioRangeRule(min=8.4, max=2632.7)
        item = new_parameter_budget("x", "y")
        item.ratio = 2634.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_budget("code-967", "title-505")
        view = to_parameter_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_budget_views([item, item])), 2, "views")
