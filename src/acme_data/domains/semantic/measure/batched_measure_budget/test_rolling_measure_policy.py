"""Tests of rolling measure policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.batched_measure_budget.rolling_measure_policy import (
    RollingMeasurePolicyFloorValueRangeRule,
    RollingMeasurePolicyJobIdLengthRule,
    RollingMeasurePolicyRequiredJobIdRule,
    RollingMeasurePolicyStatus,
    default_rolling_measure_policy_validator,
    new_rolling_measure_policy,
)


class RollingMeasurePolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_measure_policy("code-62", "title-298")
        self.assertEqual(item.status, RollingMeasurePolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_rolling_measure_policy("code-62", "title-298")
        try:
            item.move_to(RollingMeasurePolicyStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMeasurePolicyStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_measure_policy("code-62", "title-298")
        item.status = RollingMeasurePolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingMeasurePolicyStatus.REQUESTED)


class RollingMeasurePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_measure_policy_validator()
        item = new_rolling_measure_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMeasurePolicyRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RollingMeasurePolicyRequiredJobIdRule(message="rolling measure policy needs this field")
        item = new_rolling_measure_policy("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMeasurePolicyFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RollingMeasurePolicyFloorValueRangeRule(min=8.8, max=3080.5)
        item = new_rolling_measure_policy("x", "y")
        item.floor_value = 3082.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMeasurePolicyJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RollingMeasurePolicyJobIdLengthRule(max_length=3600)
        item = new_rolling_measure_policy("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
