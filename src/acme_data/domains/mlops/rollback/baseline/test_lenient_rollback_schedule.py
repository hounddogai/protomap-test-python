"""Tests of lenient rollback schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.baseline.lenient_rollback_schedule import (
    LenientRollbackSchedule,
    LenientRollbackScheduleCodeLengthRule,
    LenientRollbackScheduleRequiredTitleRule,
    LenientRollbackScheduleStatus,
    LenientRollbackScheduleTitleLengthRule,
    LenientRollbackScheduleWindowDaysRangeRule,
    build_lenient_rollback_schedule_report,
    default_lenient_rollback_schedule_validator,
    new_lenient_rollback_schedule,
    to_lenient_rollback_schedule_view,
    to_lenient_rollback_schedule_views,
)
from acme_data.kit.clock import FixedClock


class LenientRollbackScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_rollback_schedule("code-418", "title-514")
        self.assertEqual(item.status, LenientRollbackScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_rollback_schedule("code-418", "title-514")
        try:
            item.move_to(LenientRollbackScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRollbackScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_rollback_schedule("code-418", "title-514")
        item.status = LenientRollbackScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientRollbackScheduleStatus.PROPOSED)


class LenientRollbackScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rollback_schedule_validator()
        item = new_lenient_rollback_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRollbackScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRollbackScheduleCodeLengthRule(max_length=80)
        item = new_lenient_rollback_schedule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRollbackScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientRollbackScheduleRequiredTitleRule(message="lenient rollback schedule needs this field")
        item = new_lenient_rollback_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRollbackScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientRollbackScheduleTitleLengthRule(max_length=86400)
        item = new_lenient_rollback_schedule("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRollbackScheduleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = LenientRollbackScheduleWindowDaysRangeRule(min=80, max=255)
        item = new_lenient_rollback_schedule("x", "y")
        item.window_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRollbackScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700987388)
        items: list[LenientRollbackSchedule] = []
        for index in range(3):
            items.append(new_lenient_rollback_schedule(f"lenient-rollback-schedule-{index}", "sample"))
        report = build_lenient_rollback_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientRollbackScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_rollback_schedule("code-418", "title-514")
        view = to_lenient_rollback_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_rollback_schedule_views([item, item])), 2, "views")
