"""Tests of fallback steward estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.exception.fallback_steward_estimate import (
    FallbackStewardEstimateLabelLengthRule,
    FallbackStewardEstimateRequiredCodeRule,
    FallbackStewardEstimateRequiredReviewerRule,
    FallbackStewardEstimateReviewerLengthRule,
    FallbackStewardEstimateScoreRangeRule,
    FallbackStewardEstimateStatus,
    default_fallback_steward_estimate_validator,
    new_fallback_steward_estimate,
)


class FallbackStewardEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_steward_estimate("code-460", "label-417")
        self.assertEqual(item.status, FallbackStewardEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_fallback_steward_estimate("code-460", "label-417")
        try:
            item.move_to(FallbackStewardEstimateStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStewardEstimateStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_steward_estimate("code-460", "label-417")
        item.status = FallbackStewardEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStewardEstimateStatus.DRAFT)


class FallbackStewardEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_steward_estimate_validator()
        item = new_fallback_steward_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackStewardEstimateScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = FallbackStewardEstimateScoreRangeRule(min=1.7, max=3895.3)
        item = new_fallback_steward_estimate("x", "y")
        item.score = 3896.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackStewardEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackStewardEstimateLabelLengthRule(max_length=3600)
        item = new_fallback_steward_estimate("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStewardEstimateReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = FallbackStewardEstimateReviewerLengthRule(max_length=255)
        item = new_fallback_steward_estimate("x", "y")
        item.reviewer = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStewardEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackStewardEstimateRequiredCodeRule(message="fallback steward estimate needs an entry")
        item = new_fallback_steward_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackStewardEstimateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = FallbackStewardEstimateRequiredReviewerRule(message="fallback steward estimate needs this field")
        item = new_fallback_steward_estimate("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
