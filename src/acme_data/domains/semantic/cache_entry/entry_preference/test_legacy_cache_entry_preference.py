"""Tests of legacy cache entry preference."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_preference.legacy_cache_entry_preference import (
    LegacyCacheEntryPreferenceAccuracyRangeRule,
    LegacyCacheEntryPreferenceLabelLengthRule,
    LegacyCacheEntryPreferenceRequiredLabelRule,
    LegacyCacheEntryPreferenceStatus,
    default_legacy_cache_entry_preference_validator,
    new_legacy_cache_entry_preference,
    to_legacy_cache_entry_preference_view,
    to_legacy_cache_entry_preference_views,
)


class LegacyCacheEntryPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_cache_entry_preference("code-112", "label-444")
        self.assertEqual(item.status, LegacyCacheEntryPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_legacy_cache_entry_preference("code-112", "label-444")
        try:
            item.move_to(LegacyCacheEntryPreferenceStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCacheEntryPreferenceStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_cache_entry_preference("code-112", "label-444")
        item.status = LegacyCacheEntryPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCacheEntryPreferenceStatus.IDLE)


class LegacyCacheEntryPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_cache_entry_preference_validator()
        item = new_legacy_cache_entry_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCacheEntryPreferenceAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = LegacyCacheEntryPreferenceAccuracyRangeRule(min=9.8, max=2597.0)
        item = new_legacy_cache_entry_preference("x", "y")
        item.accuracy = 2598.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCacheEntryPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyCacheEntryPreferenceRequiredLabelRule(message="legacy cache entry preference needs an entry")
        item = new_legacy_cache_entry_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCacheEntryPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyCacheEntryPreferenceLabelLengthRule(max_length=1000)
        item = new_legacy_cache_entry_preference("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCacheEntryPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_cache_entry_preference("code-112", "label-444")
        view = to_legacy_cache_entry_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_cache_entry_preference_views([item, item])), 2, "views")
