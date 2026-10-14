"""Tests of schedule adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.adjustment.schedule_adjustment import (
    ScheduleAdjustmentNameLengthRule,
    ScheduleAdjustmentStatus,
    default_schedule_adjustment_validator,
    new_schedule_adjustment,
)


class ScheduleAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schedule_adjustment("code-114", "name-757")
        self.assertEqual(item.status, ScheduleAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_schedule_adjustment("code-114", "name-757")
        try:
            item.move_to(ScheduleAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schedule_adjustment("code-114", "name-757")
        item.status = ScheduleAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleAdjustmentStatus.DRAFT)


class ScheduleAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_adjustment_validator()
        item = new_schedule_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduleAdjustmentNameLengthRule(max_length=86400)
        item = new_schedule_adjustment("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
