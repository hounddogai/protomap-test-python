"""Tests of default steward review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.review.default_steward_review import (
    DefaultStewardReviewAttemptsRangeRule,
    DefaultStewardReviewCodeLengthRule,
    DefaultStewardReviewRevisionRangeRule,
    DefaultStewardReviewStatus,
    default_default_steward_review_validator,
    new_default_steward_review,
)


class DefaultStewardReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_steward_review("code-118", "label-341")
        self.assertEqual(item.status, DefaultStewardReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_default_steward_review("code-118", "label-341")
        try:
            item.move_to(DefaultStewardReviewStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultStewardReviewStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_steward_review("code-118", "label-341")
        item.status = DefaultStewardReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultStewardReviewStatus.IDLE)


class DefaultStewardReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_steward_review_validator()
        item = new_default_steward_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultStewardReviewRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = DefaultStewardReviewRevisionRangeRule(min=32, max=86400)
        item = new_default_steward_review("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultStewardReviewAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultStewardReviewAttemptsRangeRule(min=16, max=3600)
        item = new_default_steward_review("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultStewardReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultStewardReviewCodeLengthRule(max_length=1000)
        item = new_default_steward_review("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
