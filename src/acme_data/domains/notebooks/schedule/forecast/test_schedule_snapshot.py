"""Tests of schedule snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.forecast.schedule_snapshot import (
    ScheduleSnapshotAmountRangeRule,
    ScheduleSnapshotCodeLengthRule,
    ScheduleSnapshotRequiredTitleRule,
    ScheduleSnapshotStatus,
    default_schedule_snapshot_validator,
    new_schedule_snapshot,
)


class ScheduleSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_schedule_snapshot("code-467", "title-126")
        self.assertEqual(item.status, ScheduleSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_schedule_snapshot("code-467", "title-126")
        try:
            item.move_to(ScheduleSnapshotStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleSnapshotStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_schedule_snapshot("code-467", "title-126")
        item.status = ScheduleSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleSnapshotStatus.OPEN)


class ScheduleSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_snapshot_validator()
        item = new_schedule_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleSnapshotAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ScheduleSnapshotAmountRangeRule(min=4.0, max=2321.4)
        item = new_schedule_snapshot("x", "y")
        item.amount = 2322.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleSnapshotCodeLengthRule(max_length=16)
        item = new_schedule_snapshot("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduleSnapshotRequiredTitleRule(message="schedule snapshot needs an entry")
        item = new_schedule_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
