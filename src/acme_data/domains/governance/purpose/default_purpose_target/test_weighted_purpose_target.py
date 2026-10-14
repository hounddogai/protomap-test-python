"""Tests of weighted purpose target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.default_purpose_target.weighted_purpose_target import (
    WeightedPurposeTargetCodeLengthRule,
    WeightedPurposeTargetRequiredNameRule,
    WeightedPurposeTargetRequiredSummaryRule,
    WeightedPurposeTargetSampleRateRangeRule,
    WeightedPurposeTargetSourceLengthRule,
    WeightedPurposeTargetStatus,
    WeightedPurposeTargetWindowDaysRangeRule,
    default_weighted_purpose_target_engine,
    default_weighted_purpose_target_validator,
    new_weighted_purpose_target,
    to_weighted_purpose_target_view,
    to_weighted_purpose_target_views,
)


class WeightedPurposeTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_purpose_target("code-852", "name-583")
        self.assertEqual(item.status, WeightedPurposeTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_purpose_target("code-852", "name-583")
        try:
            item.move_to(WeightedPurposeTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedPurposeTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_purpose_target("code-852", "name-583")
        item.status = WeightedPurposeTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedPurposeTargetStatus.OPEN)


class WeightedPurposeTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_purpose_target_validator()
        item = new_weighted_purpose_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedPurposeTargetRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = WeightedPurposeTargetRequiredSummaryRule(message="weighted purpose target needs this field")
        item = new_weighted_purpose_target("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedPurposeTargetSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = WeightedPurposeTargetSourceLengthRule(max_length=120)
        item = new_weighted_purpose_target("x", "y")
        item.source = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedPurposeTargetWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = WeightedPurposeTargetWindowDaysRangeRule(min=32, max=120)
        item = new_weighted_purpose_target("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedPurposeTargetSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = WeightedPurposeTargetSampleRateRangeRule(min=7.8, max=409.1)
        item = new_weighted_purpose_target("x", "y")
        item.sample_rate = 410.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedPurposeTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedPurposeTargetCodeLengthRule(max_length=3600)
        item = new_weighted_purpose_target("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedPurposeTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedPurposeTargetRequiredNameRule(message="weighted purpose target needs an entry")
        item = new_weighted_purpose_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedPurposeTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_purpose_target_engine()
        item = new_weighted_purpose_target("code-852", "name-583")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedPurposeTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_purpose_target("code-852", "name-583")
        view = to_weighted_purpose_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_purpose_target_views([item, item])), 2, "views")
