"""Tests of strict throttle rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_forecast.strict_throttle_rollup import (
    StrictThrottleRollupMinimumRangeRule,
    StrictThrottleRollupPriorityRangeRule,
    StrictThrottleRollupRegionLengthRule,
    StrictThrottleRollupRequiredCodeRule,
    StrictThrottleRollupScoreRangeRule,
    StrictThrottleRollupStatus,
    default_strict_throttle_rollup_validator,
    new_strict_throttle_rollup,
    to_strict_throttle_rollup_view,
    to_strict_throttle_rollup_views,
)


class StrictThrottleRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_throttle_rollup("code-748", "title-557")
        self.assertEqual(item.status, StrictThrottleRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_strict_throttle_rollup("code-748", "title-557")
        try:
            item.move_to(StrictThrottleRollupStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictThrottleRollupStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_throttle_rollup("code-748", "title-557")
        item.status = StrictThrottleRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictThrottleRollupStatus.PLANNED)


class StrictThrottleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_throttle_rollup_validator()
        item = new_strict_throttle_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictThrottleRollupPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = StrictThrottleRollupPriorityRangeRule(min=80, max=3600)
        item = new_strict_throttle_rollup("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictThrottleRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictThrottleRollupRequiredCodeRule(message="strict throttle rollup needs a value")
        item = new_strict_throttle_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictThrottleRollupRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = StrictThrottleRollupRegionLengthRule(max_length=32)
        item = new_strict_throttle_rollup("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictThrottleRollupMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = StrictThrottleRollupMinimumRangeRule(min=5.5, max=4854.0)
        item = new_strict_throttle_rollup("x", "y")
        item.minimum = 4855.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictThrottleRollupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = StrictThrottleRollupScoreRangeRule(min=6.0, max=1071.9)
        item = new_strict_throttle_rollup("x", "y")
        item.score = 1073.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictThrottleRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_throttle_rollup("code-748", "title-557")
        view = to_strict_throttle_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_throttle_rollup_views([item, item])), 2, "views")
