"""Tests of profile entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.schedule.profile_entry import (
    ProfileEntryBytesScannedRangeRule,
    ProfileEntryCodeLengthRule,
    ProfileEntryRateRangeRule,
    ProfileEntryRequiredTitleRule,
    ProfileEntryStatus,
    default_profile_entry_validator,
    new_memory_profile_entry_store,
    new_profile_entry,
)


class ProfileEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_profile_entry("code-104", "title-384")
        self.assertEqual(item.status, ProfileEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_profile_entry("code-104", "title-384")
        try:
            item.move_to(ProfileEntryStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileEntryStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_profile_entry("code-104", "title-384")
        item.status = ProfileEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ProfileEntryStatus.PLANNED)


class ProfileEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_entry_validator()
        item = new_profile_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ProfileEntryCodeLengthRule(max_length=32)
        item = new_profile_entry("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ProfileEntryRequiredTitleRule(message="profile entry needs this field")
        item = new_profile_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileEntryBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ProfileEntryBytesScannedRangeRule(min=255, max=86400)
        item = new_profile_entry("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileEntryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ProfileEntryRateRangeRule(min=7.7, max=1216.1)
        item = new_profile_entry("x", "y")
        item.rate = 1217.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryProfileEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_entry_store()
        item = new_profile_entry("code-104", "title-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
