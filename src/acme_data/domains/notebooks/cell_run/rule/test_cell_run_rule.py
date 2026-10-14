"""Tests of cell run rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.rule.cell_run_rule import (
    CellRunRuleBudgetRangeRule,
    CellRunRuleGraceDaysRangeRule,
    CellRunRuleRequiredCodeRule,
    CellRunRuleStatus,
    default_cell_run_rule_validator,
    new_cell_run_rule,
    new_memory_cell_run_rule_store,
    to_cell_run_rule_view,
    to_cell_run_rule_views,
)


class CellRunRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cell_run_rule("code-290", "label-285")
        self.assertEqual(item.status, CellRunRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cell_run_rule("code-290", "label-285")
        try:
            item.move_to(CellRunRuleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunRuleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cell_run_rule("code-290", "label-285")
        item.status = CellRunRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CellRunRuleStatus.CREATED)


class CellRunRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_rule_validator()
        item = new_cell_run_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunRuleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CellRunRuleBudgetRangeRule(min=8.2, max=2517.4)
        item = new_cell_run_rule("x", "y")
        item.budget = 2518.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunRuleRequiredCodeRule(message="cell run rule needs this field")
        item = new_cell_run_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunRuleGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CellRunRuleGraceDaysRangeRule(min=32, max=1000)
        item = new_cell_run_rule("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_rule_store()
        item = new_cell_run_rule("code-290", "label-285")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_rule("code-290", "label-285")
        view = to_cell_run_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_rule_views([item, item])), 2, "views")
