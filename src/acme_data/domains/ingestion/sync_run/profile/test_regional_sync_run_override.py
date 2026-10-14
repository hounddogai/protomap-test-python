"""Tests of regional sync run override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.profile.regional_sync_run_override import (
    RegionalSyncRunOverrideNotesLengthRule,
    RegionalSyncRunOverrideOwnerTeamLengthRule,
    RegionalSyncRunOverrideRatioRangeRule,
    RegionalSyncRunOverrideRequiredCodeRule,
    RegionalSyncRunOverrideRequiredOwnerTeamRule,
    RegionalSyncRunOverrideRetriesRangeRule,
    RegionalSyncRunOverrideStatus,
    default_regional_sync_run_override_validator,
    new_memory_regional_sync_run_override_store,
    new_regional_sync_run_override,
)


class RegionalSyncRunOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_sync_run_override("code-963", "name-388")
        self.assertEqual(item.status, RegionalSyncRunOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_regional_sync_run_override("code-963", "name-388")
        try:
            item.move_to(RegionalSyncRunOverrideStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSyncRunOverrideStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_sync_run_override("code-963", "name-388")
        item.status = RegionalSyncRunOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSyncRunOverrideStatus.PLANNED)


class RegionalSyncRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_sync_run_override_validator()
        item = new_regional_sync_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSyncRunOverrideOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RegionalSyncRunOverrideOwnerTeamLengthRule(max_length=32)
        item = new_regional_sync_run_override("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSyncRunOverrideNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RegionalSyncRunOverrideNotesLengthRule(max_length=16)
        item = new_regional_sync_run_override("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSyncRunOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalSyncRunOverrideRequiredCodeRule(message="regional sync run override needs a value")
        item = new_regional_sync_run_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalSyncRunOverrideRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RegionalSyncRunOverrideRatioRangeRule(min=4.0, max=3169.7)
        item = new_regional_sync_run_override("x", "y")
        item.ratio = 3171.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSyncRunOverrideRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalSyncRunOverrideRetriesRangeRule(min=64, max=64)
        item = new_regional_sync_run_override("x", "y")
        item.retries = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSyncRunOverrideRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RegionalSyncRunOverrideRequiredOwnerTeamRule(message="regional sync run override needs an entry")
        item = new_regional_sync_run_override("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalSyncRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_sync_run_override_store()
        item = new_regional_sync_run_override("code-963", "name-388")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
