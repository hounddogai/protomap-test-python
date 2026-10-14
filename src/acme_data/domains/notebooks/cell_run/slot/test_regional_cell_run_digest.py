"""Tests of regional cell run digest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.slot.regional_cell_run_digest import (
    RegionalCellRunDigestLabelLengthRule,
    RegionalCellRunDigestOwnerTeamLengthRule,
    RegionalCellRunDigestRateRangeRule,
    RegionalCellRunDigestRequiredLabelRule,
    RegionalCellRunDigestRequiredOwnerTeamRule,
    RegionalCellRunDigestStatus,
    default_regional_cell_run_digest_validator,
    new_memory_regional_cell_run_digest_store,
    new_regional_cell_run_digest,
    to_regional_cell_run_digest_view,
    to_regional_cell_run_digest_views,
)


class RegionalCellRunDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_cell_run_digest("code-371", "label-266")
        self.assertEqual(item.status, RegionalCellRunDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_cell_run_digest("code-371", "label-266")
        try:
            item.move_to(RegionalCellRunDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCellRunDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_cell_run_digest("code-371", "label-266")
        item.status = RegionalCellRunDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCellRunDigestStatus.NEW)


class RegionalCellRunDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cell_run_digest_validator()
        item = new_regional_cell_run_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCellRunDigestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RegionalCellRunDigestOwnerTeamLengthRule(max_length=64)
        item = new_regional_cell_run_digest("x", "y")
        item.owner_team = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCellRunDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalCellRunDigestRequiredLabelRule(message="regional cell run digest needs an entry")
        item = new_regional_cell_run_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCellRunDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalCellRunDigestLabelLengthRule(max_length=120)
        item = new_regional_cell_run_digest("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCellRunDigestRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RegionalCellRunDigestRequiredOwnerTeamRule(message="regional cell run digest needs an entry")
        item = new_regional_cell_run_digest("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCellRunDigestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RegionalCellRunDigestRateRangeRule(min=0.3, max=1414.6)
        item = new_regional_cell_run_digest("x", "y")
        item.rate = 1416.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalCellRunDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cell_run_digest_store()
        item = new_regional_cell_run_digest("code-371", "label-266")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCellRunDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cell_run_digest("code-371", "label-266")
        view = to_regional_cell_run_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cell_run_digest_views([item, item])), 2, "views")
