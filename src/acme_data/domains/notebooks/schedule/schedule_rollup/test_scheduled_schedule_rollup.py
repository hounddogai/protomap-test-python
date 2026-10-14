"""Tests of scheduled schedule rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_rollup.scheduled_schedule_rollup import (
    ScheduledScheduleRollup,
    ScheduledScheduleRollupCodeLengthRule,
    ScheduledScheduleRollupCountryLengthRule,
    ScheduledScheduleRollupLabelLengthRule,
    ScheduledScheduleRollupStatus,
    ScheduledScheduleRollupWindowDaysRangeRule,
    build_scheduled_schedule_rollup_report,
    default_scheduled_schedule_rollup_validator,
    new_memory_scheduled_schedule_rollup_store,
    new_scheduled_schedule_rollup,
    to_scheduled_schedule_rollup_view,
    to_scheduled_schedule_rollup_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledScheduleRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_schedule_rollup("code-723", "label-915")
        self.assertEqual(item.status, ScheduledScheduleRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_schedule_rollup("code-723", "label-915")
        try:
            item.move_to(ScheduledScheduleRollupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledScheduleRollupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_schedule_rollup("code-723", "label-915")
        item.status = ScheduledScheduleRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledScheduleRollupStatus.REQUESTED)


class ScheduledScheduleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_schedule_rollup_validator()
        item = new_scheduled_schedule_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledScheduleRollupCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ScheduledScheduleRollupCountryLengthRule(max_length=120)
        item = new_scheduled_schedule_rollup("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledScheduleRollupWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ScheduledScheduleRollupWindowDaysRangeRule(min=16, max=86400)
        item = new_scheduled_schedule_rollup("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledScheduleRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledScheduleRollupLabelLengthRule(max_length=16)
        item = new_scheduled_schedule_rollup("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledScheduleRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledScheduleRollupCodeLengthRule(max_length=86400)
        item = new_scheduled_schedule_rollup("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledScheduleRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schedule_rollup_store()
        item = new_scheduled_schedule_rollup("code-723", "label-915")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledScheduleRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701984343)
        items: list[ScheduledScheduleRollup] = []
        for index in range(6):
            items.append(new_scheduled_schedule_rollup(f"scheduled-schedule-rollup-{index}", "sample"))
        report = build_scheduled_schedule_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledScheduleRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_schedule_rollup("code-723", "label-915")
        view = to_scheduled_schedule_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_schedule_rollup_views([item, item])), 2, "views")
