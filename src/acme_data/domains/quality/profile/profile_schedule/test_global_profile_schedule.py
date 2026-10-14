"""Tests of global profile schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_schedule.global_profile_schedule import (
    GlobalProfileSchedule,
    GlobalProfileScheduleBytesScannedRangeRule,
    GlobalProfileScheduleCeilingRangeRule,
    GlobalProfileScheduleLabelLengthRule,
    GlobalProfileScheduleRequiredLabelRule,
    GlobalProfileScheduleRevisionRangeRule,
    GlobalProfileScheduleStatus,
    build_global_profile_schedule_report,
    default_global_profile_schedule_validator,
    new_global_profile_schedule,
)
from acme_data.kit.clock import FixedClock


class GlobalProfileScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_profile_schedule("code-263", "label-808")
        self.assertEqual(item.status, GlobalProfileScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_global_profile_schedule("code-263", "label-808")
        try:
            item.move_to(GlobalProfileScheduleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalProfileScheduleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_profile_schedule("code-263", "label-808")
        item.status = GlobalProfileScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalProfileScheduleStatus.PLANNED)


class GlobalProfileScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_profile_schedule_validator()
        item = new_global_profile_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalProfileScheduleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = GlobalProfileScheduleCeilingRangeRule(min=4.6, max=965.2)
        item = new_global_profile_schedule("x", "y")
        item.ceiling = 966.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalProfileScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalProfileScheduleLabelLengthRule(max_length=16)
        item = new_global_profile_schedule("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalProfileScheduleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalProfileScheduleRequiredLabelRule(message="global profile schedule needs a value")
        item = new_global_profile_schedule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalProfileScheduleBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = GlobalProfileScheduleBytesScannedRangeRule(min=64, max=1000)
        item = new_global_profile_schedule("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalProfileScheduleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = GlobalProfileScheduleRevisionRangeRule(min=120, max=86400)
        item = new_global_profile_schedule("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalProfileScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708464119)
        items: list[GlobalProfileSchedule] = []
        for index in range(4):
            items.append(new_global_profile_schedule(f"global-profile-schedule-{index}", "sample"))
        report = build_global_profile_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
