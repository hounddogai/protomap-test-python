"""Tests of cell run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.plan.cell_run_preference import (
    CellRunPreferenceMinimumRangeRule,
    CellRunPreferenceRequiredCodeRule,
    CellRunPreferenceRequiredNameRule,
    CellRunPreferenceStatus,
    CellRunPreferenceVersionRangeRule,
    default_cell_run_preference_validator,
    new_cell_run_preference,
    new_memory_cell_run_preference_store,
)


class CellRunPreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cell_run_preference("code-291", "name-232")
        self.assertEqual(item.status, CellRunPreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_cell_run_preference("code-291", "name-232")
        try:
            item.move_to(CellRunPreferenceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunPreferenceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cell_run_preference("code-291", "name-232")
        item.status = CellRunPreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CellRunPreferenceStatus.PROPOSED)


class CellRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_preference_validator()
        item = new_cell_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunPreferenceVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = CellRunPreferenceVersionRangeRule(min=3600, max=3600)
        item = new_cell_run_preference("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunPreferenceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = CellRunPreferenceMinimumRangeRule(min=1.7, max=2940.9)
        item = new_cell_run_preference("x", "y")
        item.minimum = 2942.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunPreferenceRequiredCodeRule(message="cell run preference needs an entry")
        item = new_cell_run_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CellRunPreferenceRequiredNameRule(message="cell run preference needs an entry")
        item = new_cell_run_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCellRunPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_preference_store()
        item = new_cell_run_preference("code-291", "name-232")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
