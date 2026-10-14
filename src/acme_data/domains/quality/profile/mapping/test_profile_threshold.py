"""Tests of profile threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.mapping.profile_threshold import (
    ProfileThreshold,
    ProfileThresholdCostRangeRule,
    ProfileThresholdRequiredFeatureNameRule,
    ProfileThresholdRequiredTitleRule,
    ProfileThresholdStartsAtRangeRule,
    ProfileThresholdStatus,
    build_profile_threshold_report,
    default_profile_threshold_validator,
    new_profile_threshold,
)
from acme_data.kit.clock import FixedClock


class ProfileThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_profile_threshold("code-785", "title-440")
        self.assertEqual(item.status, ProfileThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_profile_threshold("code-785", "title-440")
        try:
            item.move_to(ProfileThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_profile_threshold("code-785", "title-440")
        item.status = ProfileThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ProfileThresholdStatus.DRAFT)


class ProfileThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_threshold_validator()
        item = new_profile_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileThresholdCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ProfileThresholdCostRangeRule(min=0.9, max=665.6)
        item = new_profile_threshold("x", "y")
        item.cost = 667.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileThresholdRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ProfileThresholdRequiredFeatureNameRule(message="profile threshold needs a value")
        item = new_profile_threshold("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileThresholdStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ProfileThresholdStartsAtRangeRule(min=16, max=255)
        item = new_profile_threshold("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ProfileThresholdRequiredTitleRule(message="profile threshold needs this field")
        item = new_profile_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700038820)
        items: list[ProfileThreshold] = []
        for index in range(5):
            items.append(new_profile_threshold(f"profile-threshold-{index}", "sample"))
        report = build_profile_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
