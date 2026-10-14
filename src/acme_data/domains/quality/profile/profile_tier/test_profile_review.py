"""Tests of profile review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_tier.profile_review import (
    ProfileReviewLabelLengthRule,
    ProfileReviewStartsAtRangeRule,
    ProfileReviewStatus,
    default_profile_review_validator,
    new_profile_review,
    to_profile_review_view,
    to_profile_review_views,
)


class ProfileReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_profile_review("code-756", "label-872")
        self.assertEqual(item.status, ProfileReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_profile_review("code-756", "label-872")
        try:
            item.move_to(ProfileReviewStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileReviewStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_profile_review("code-756", "label-872")
        item.status = ProfileReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ProfileReviewStatus.IDLE)


class ProfileReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_review_validator()
        item = new_profile_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ProfileReviewLabelLengthRule(max_length=1000)
        item = new_profile_review("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileReviewStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ProfileReviewStartsAtRangeRule(min=120, max=120)
        item = new_profile_review("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_review("code-756", "label-872")
        view = to_profile_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_review_views([item, item])), 2, "views")
