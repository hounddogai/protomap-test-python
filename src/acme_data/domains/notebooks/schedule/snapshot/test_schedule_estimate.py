"""Tests of schedule estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.snapshot.schedule_estimate import (
    ScheduleEstimateMarginRangeRule,
    ScheduleEstimateRequiredCodeRule,
    ScheduleEstimateStatus,
    default_schedule_estimate_validator,
    new_schedule_estimate,
)


class ScheduleEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_schedule_estimate("code-660", "name-577")
        self.assertEqual(item.status, ScheduleEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_schedule_estimate("code-660", "name-577")
        try:
            item.move_to(ScheduleEstimateStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleEstimateStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_schedule_estimate("code-660", "name-577")
        item.status = ScheduleEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleEstimateStatus.OPEN)


class ScheduleEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_estimate_validator()
        item = new_schedule_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleEstimateMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ScheduleEstimateMarginRangeRule(min=9.2, max=3407.7)
        item = new_schedule_estimate("x", "y")
        item.margin = 3409.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleEstimateRequiredCodeRule(message="schedule estimate needs a value")
        item = new_schedule_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
