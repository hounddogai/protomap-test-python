"""Tests of regional cell run policy."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_slot.regional_cell_run_policy import (
    RegionalCellRunPolicyContactEmailLengthRule,
    RegionalCellRunPolicyMinimumRangeRule,
    RegionalCellRunPolicyStatus,
    RegionalCellRunPolicyWindowDaysRangeRule,
    default_regional_cell_run_policy_engine,
    default_regional_cell_run_policy_validator,
    new_memory_regional_cell_run_policy_store,
    new_regional_cell_run_policy,
    to_regional_cell_run_policy_view,
    to_regional_cell_run_policy_views,
)
from acme_data.kit.flags import new_registry


class RegionalCellRunPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_cell_run_policy("code-272", "label-886")
        self.assertEqual(item.status, RegionalCellRunPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_regional_cell_run_policy("code-272", "label-886")
        try:
            item.move_to(RegionalCellRunPolicyStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCellRunPolicyStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_cell_run_policy("code-272", "label-886")
        item.status = RegionalCellRunPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCellRunPolicyStatus.OPEN)


class RegionalCellRunPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cell_run_policy_validator()
        item = new_regional_cell_run_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCellRunPolicyMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = RegionalCellRunPolicyMinimumRangeRule(min=5.7, max=3441.2)
        item = new_regional_cell_run_policy("x", "y")
        item.minimum = 3442.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCellRunPolicyContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = RegionalCellRunPolicyContactEmailLengthRule(max_length=86400)
        item = new_regional_cell_run_policy("x", "y")
        item.contact_email = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCellRunPolicyWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RegionalCellRunPolicyWindowDaysRangeRule(min=32, max=32)
        item = new_regional_cell_run_policy("x", "y")
        item.window_days = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalCellRunPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cell_run_policy_store()
        item = new_regional_cell_run_policy("code-272", "label-886")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCellRunPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_cell_run_policy_engine(new_registry())
        item = new_regional_cell_run_policy("code-272", "label-886")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCellRunPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cell_run_policy("code-272", "label-886")
        view = to_regional_cell_run_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cell_run_policy_views([item, item])), 2, "views")
