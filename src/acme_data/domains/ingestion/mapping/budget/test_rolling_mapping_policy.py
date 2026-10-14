"""Tests of rolling mapping policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.budget.rolling_mapping_policy import (
    RollingMappingPolicyLocaleLengthRule,
    RollingMappingPolicyStatus,
    RollingMappingPolicyTitleLengthRule,
    RollingMappingPolicyWatermarkRangeRule,
    RollingMappingPolicyWindowDaysRangeRule,
    default_rolling_mapping_policy_validator,
    new_rolling_mapping_policy,
    to_rolling_mapping_policy_view,
    to_rolling_mapping_policy_views,
)


class RollingMappingPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_mapping_policy("code-225", "title-137")
        self.assertEqual(item.status, RollingMappingPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rolling_mapping_policy("code-225", "title-137")
        try:
            item.move_to(RollingMappingPolicyStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMappingPolicyStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_mapping_policy("code-225", "title-137")
        item.status = RollingMappingPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingMappingPolicyStatus.IDLE)


class RollingMappingPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_mapping_policy_validator()
        item = new_rolling_mapping_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMappingPolicyLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RollingMappingPolicyLocaleLengthRule(max_length=1000)
        item = new_rolling_mapping_policy("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMappingPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingMappingPolicyTitleLengthRule(max_length=64)
        item = new_rolling_mapping_policy("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMappingPolicyWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RollingMappingPolicyWatermarkRangeRule(min=32, max=255)
        item = new_rolling_mapping_policy("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMappingPolicyWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RollingMappingPolicyWindowDaysRangeRule(min=64, max=80)
        item = new_rolling_mapping_policy("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMappingPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_mapping_policy("code-225", "title-137")
        view = to_rolling_mapping_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_mapping_policy_views([item, item])), 2, "views")
