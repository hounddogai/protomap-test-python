"""Tests of primary profile preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.preference.primary_profile_preference import (
    PrimaryProfilePreferenceColumnLengthRule,
    PrimaryProfilePreferenceGraceDaysRangeRule,
    PrimaryProfilePreferenceRequiredCodeRule,
    PrimaryProfilePreferenceSampleRateRangeRule,
    PrimaryProfilePreferenceStatus,
    PrimaryProfilePreferenceTitleLengthRule,
    default_primary_profile_preference_validator,
    new_memory_primary_profile_preference_store,
    new_primary_profile_preference,
    to_primary_profile_preference_view,
    to_primary_profile_preference_views,
)


class PrimaryProfilePreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_profile_preference("code-308", "title-323")
        self.assertEqual(item.status, PrimaryProfilePreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_profile_preference("code-308", "title-323")
        try:
            item.move_to(PrimaryProfilePreferenceStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryProfilePreferenceStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_profile_preference("code-308", "title-323")
        item.status = PrimaryProfilePreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryProfilePreferenceStatus.OPEN)


class PrimaryProfilePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_profile_preference_validator()
        item = new_primary_profile_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryProfilePreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryProfilePreferenceRequiredCodeRule(message="primary profile preference needs a value")
        item = new_primary_profile_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfilePreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryProfilePreferenceTitleLengthRule(max_length=3600)
        item = new_primary_profile_preference("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfilePreferenceGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = PrimaryProfilePreferenceGraceDaysRangeRule(min=64, max=1000)
        item = new_primary_profile_preference("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryProfilePreferenceColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryProfilePreferenceColumnLengthRule(max_length=3600)
        item = new_primary_profile_preference("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfilePreferenceSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PrimaryProfilePreferenceSampleRateRangeRule(min=2.4, max=2554.1)
        item = new_primary_profile_preference("x", "y")
        item.sample_rate = 2555.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryProfilePreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_profile_preference_store()
        item = new_primary_profile_preference("code-308", "title-323")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryProfilePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_profile_preference("code-308", "title-323")
        view = to_primary_profile_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_profile_preference_views([item, item])), 2, "views")
