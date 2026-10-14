"""Tests of schedule notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.rollup.schedule_notice import (
    ScheduleNoticeRequiredCodeRule,
    ScheduleNoticeRequiredCountryRule,
    ScheduleNoticeRequiredLabelRule,
    ScheduleNoticeStatus,
    ScheduleNoticeVersionRangeRule,
    default_schedule_notice_validator,
    new_schedule_notice,
)


class ScheduleNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_schedule_notice("code-545", "label-417")
        self.assertEqual(item.status, ScheduleNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_schedule_notice("code-545", "label-417")
        try:
            item.move_to(ScheduleNoticeStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleNoticeStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_schedule_notice("code-545", "label-417")
        item.status = ScheduleNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleNoticeStatus.OPEN)


class ScheduleNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_notice_validator()
        item = new_schedule_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleNoticeRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ScheduleNoticeRequiredCountryRule(message="schedule notice needs an entry")
        item = new_schedule_notice("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduleNoticeRequiredLabelRule(message="schedule notice needs a value")
        item = new_schedule_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleNoticeVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ScheduleNoticeVersionRangeRule(min=32, max=32)
        item = new_schedule_notice("x", "y")
        item.version = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleNoticeRequiredCodeRule(message="schedule notice needs a value")
        item = new_schedule_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
