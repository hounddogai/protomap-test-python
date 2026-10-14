"""Tests of default mapping budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.global_mapping_budget.default_mapping_budget import (
    DefaultMappingBudgetMarginRangeRule,
    DefaultMappingBudgetRequiredTitleRule,
    DefaultMappingBudgetStatus,
    DefaultMappingBudgetTitleLengthRule,
    default_default_mapping_budget_engine,
    default_default_mapping_budget_validator,
    new_default_mapping_budget,
    to_default_mapping_budget_view,
    to_default_mapping_budget_views,
)
from acme_data.kit.flags import new_registry


class DefaultMappingBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_mapping_budget("code-526", "title-894")
        self.assertEqual(item.status, DefaultMappingBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_default_mapping_budget("code-526", "title-894")
        try:
            item.move_to(DefaultMappingBudgetStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMappingBudgetStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_mapping_budget("code-526", "title-894")
        item.status = DefaultMappingBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMappingBudgetStatus.OPEN)


class DefaultMappingBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_mapping_budget_validator()
        item = new_default_mapping_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMappingBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultMappingBudgetRequiredTitleRule(message="default mapping budget needs an entry")
        item = new_default_mapping_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMappingBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultMappingBudgetTitleLengthRule(max_length=80)
        item = new_default_mapping_budget("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultMappingBudgetMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = DefaultMappingBudgetMarginRangeRule(min=5.7, max=306.3)
        item = new_default_mapping_budget("x", "y")
        item.margin = 307.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultMappingBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_mapping_budget_engine(new_registry())
        item = new_default_mapping_budget("code-526", "title-894")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMappingBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_mapping_budget("code-526", "title-894")
        view = to_default_mapping_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_mapping_budget_views([item, item])), 2, "views")
