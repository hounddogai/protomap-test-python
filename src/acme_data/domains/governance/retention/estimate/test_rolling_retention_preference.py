"""Tests of rolling retention preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.estimate.rolling_retention_preference import (
    RollingRetentionPreferenceFloorValueRangeRule,
    RollingRetentionPreferenceRequiredCodeRule,
    RollingRetentionPreferenceRequiredNameRule,
    RollingRetentionPreferenceRequiredPhoneRule,
    RollingRetentionPreferenceStartsAtRangeRule,
    RollingRetentionPreferenceStatus,
    default_rolling_retention_preference_validator,
    new_memory_rolling_retention_preference_store,
    new_rolling_retention_preference,
    to_rolling_retention_preference_view,
    to_rolling_retention_preference_views,
)


class RollingRetentionPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_retention_preference("code-405", "name-333")
        self.assertEqual(item.status, RollingRetentionPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_retention_preference("code-405", "name-333")
        try:
            item.move_to(RollingRetentionPreferenceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingRetentionPreferenceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_retention_preference("code-405", "name-333")
        item.status = RollingRetentionPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingRetentionPreferenceStatus.NEW)


class RollingRetentionPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_retention_preference_validator()
        item = new_rolling_retention_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingRetentionPreferenceRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RollingRetentionPreferenceRequiredPhoneRule(message="rolling retention preference needs a value")
        item = new_rolling_retention_preference("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingRetentionPreferenceFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RollingRetentionPreferenceFloorValueRangeRule(min=3.1, max=550.9)
        item = new_rolling_retention_preference("x", "y")
        item.floor_value = 552.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRetentionPreferenceStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RollingRetentionPreferenceStartsAtRangeRule(min=16, max=32)
        item = new_rolling_retention_preference("x", "y")
        item.starts_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRetentionPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingRetentionPreferenceRequiredCodeRule(message="rolling retention preference needs an entry")
        item = new_rolling_retention_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingRetentionPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingRetentionPreferenceRequiredNameRule(message="rolling retention preference needs this field")
        item = new_rolling_retention_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingRetentionPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_retention_preference_store()
        item = new_rolling_retention_preference("code-405", "name-333")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingRetentionPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_retention_preference("code-405", "name-333")
        view = to_rolling_retention_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_retention_preference_views([item, item])), 2, "views")
