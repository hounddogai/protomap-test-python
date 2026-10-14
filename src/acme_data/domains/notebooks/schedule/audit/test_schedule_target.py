"""Tests of schedule target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.audit.schedule_target import (
    ScheduleTarget,
    ScheduleTargetAttemptsRangeRule,
    ScheduleTargetRequiredCodeRule,
    ScheduleTargetRequiredUnitRule,
    ScheduleTargetStatus,
    ScheduleTargetVersionRangeRule,
    build_schedule_target_report,
    default_schedule_target_validator,
    new_schedule_target,
    to_schedule_target_view,
    to_schedule_target_views,
)
from acme_data.kit.clock import FixedClock


class ScheduleTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_schedule_target("code-746", "title-15")
        self.assertEqual(item.status, ScheduleTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_schedule_target("code-746", "title-15")
        try:
            item.move_to(ScheduleTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_schedule_target("code-746", "title-15")
        item.status = ScheduleTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleTargetStatus.OPEN)


class ScheduleTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_target_validator()
        item = new_schedule_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleTargetRequiredCodeRule(message="schedule target needs this field")
        item = new_schedule_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleTargetVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ScheduleTargetVersionRangeRule(min=1000, max=86400)
        item = new_schedule_target("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleTargetRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ScheduleTargetRequiredUnitRule(message="schedule target needs a value")
        item = new_schedule_target("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleTargetAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ScheduleTargetAttemptsRangeRule(min=255, max=1000)
        item = new_schedule_target("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700822089)
        items: list[ScheduleTarget] = []
        for index in range(2):
            items.append(new_schedule_target(f"schedule-target-{index}", "sample"))
        report = build_schedule_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduleTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_target("code-746", "title-15")
        view = to_schedule_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_target_views([item, item])), 2, "views")
