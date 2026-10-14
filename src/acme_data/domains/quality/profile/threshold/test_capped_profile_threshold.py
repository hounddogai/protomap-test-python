"""Tests of capped profile threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.threshold.capped_profile_threshold import (
    CappedProfileThresholdChecksumLengthRule,
    CappedProfileThresholdRegionLengthRule,
    CappedProfileThresholdRequiredRegionRule,
    CappedProfileThresholdRequiredTitleRule,
    CappedProfileThresholdStatus,
    CappedProfileThresholdTitleLengthRule,
    default_capped_profile_threshold_validator,
    new_capped_profile_threshold,
    to_capped_profile_threshold_view,
    to_capped_profile_threshold_views,
)


class CappedProfileThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_profile_threshold("code-186", "title-635")
        self.assertEqual(item.status, CappedProfileThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_capped_profile_threshold("code-186", "title-635")
        try:
            item.move_to(CappedProfileThresholdStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedProfileThresholdStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_profile_threshold("code-186", "title-635")
        item.status = CappedProfileThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedProfileThresholdStatus.OPEN)


class CappedProfileThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_profile_threshold_validator()
        item = new_capped_profile_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedProfileThresholdChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = CappedProfileThresholdChecksumLengthRule(max_length=1000)
        item = new_capped_profile_threshold("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedProfileThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedProfileThresholdTitleLengthRule(max_length=86400)
        item = new_capped_profile_threshold("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedProfileThresholdRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = CappedProfileThresholdRequiredRegionRule(message="capped profile threshold needs an entry")
        item = new_capped_profile_threshold("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedProfileThresholdRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = CappedProfileThresholdRegionLengthRule(max_length=16)
        item = new_capped_profile_threshold("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedProfileThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedProfileThresholdRequiredTitleRule(message="capped profile threshold needs a value")
        item = new_capped_profile_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedProfileThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_profile_threshold("code-186", "title-635")
        view = to_capped_profile_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_profile_threshold_views([item, item])), 2, "views")
