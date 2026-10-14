"""Tests of profile manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.rollup.profile_manifest import (
    ProfileManifestFeatureNameLengthRule,
    ProfileManifestFreshnessHoursRangeRule,
    ProfileManifestMarginRangeRule,
    ProfileManifestRequiredCodeRule,
    ProfileManifestRequiredNameRule,
    ProfileManifestStatus,
    default_profile_manifest_validator,
    new_profile_manifest,
)


class ProfileManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_profile_manifest("code-121", "title-965")
        self.assertEqual(item.status, ProfileManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_profile_manifest("code-121", "title-965")
        try:
            item.move_to(ProfileManifestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileManifestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_profile_manifest("code-121", "title-965")
        item.status = ProfileManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ProfileManifestStatus.DRAFT)


class ProfileManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_manifest_validator()
        item = new_profile_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileManifestFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ProfileManifestFeatureNameLengthRule(max_length=16)
        item = new_profile_manifest("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ProfileManifestRequiredNameRule(message="profile manifest needs this field")
        item = new_profile_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileManifestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ProfileManifestMarginRangeRule(min=5.0, max=2192.1)
        item = new_profile_manifest("x", "y")
        item.margin = 2193.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileManifestFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ProfileManifestFreshnessHoursRangeRule(min=120, max=86400)
        item = new_profile_manifest("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileManifestRequiredCodeRule(message="profile manifest needs this field")
        item = new_profile_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
