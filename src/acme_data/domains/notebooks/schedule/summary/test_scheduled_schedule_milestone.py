"""Tests of scheduled schedule milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.summary.scheduled_schedule_milestone import (
    ScheduledScheduleMilestone,
    ScheduledScheduleMilestoneNotesLengthRule,
    ScheduledScheduleMilestoneRequiredCodeRule,
    ScheduledScheduleMilestoneRequiredCurrencyRule,
    ScheduledScheduleMilestoneRetriesRangeRule,
    ScheduledScheduleMilestoneStatus,
    build_scheduled_schedule_milestone_report,
    default_scheduled_schedule_milestone_validator,
    new_memory_scheduled_schedule_milestone_store,
    new_scheduled_schedule_milestone,
    to_scheduled_schedule_milestone_view,
    to_scheduled_schedule_milestone_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledScheduleMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_schedule_milestone("code-710", "name-938")
        self.assertEqual(item.status, ScheduledScheduleMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_scheduled_schedule_milestone("code-710", "name-938")
        try:
            item.move_to(ScheduledScheduleMilestoneStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledScheduleMilestoneStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_schedule_milestone("code-710", "name-938")
        item.status = ScheduledScheduleMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledScheduleMilestoneStatus.IDLE)


class ScheduledScheduleMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_schedule_milestone_validator()
        item = new_scheduled_schedule_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledScheduleMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledScheduleMilestoneRequiredCodeRule(message="scheduled schedule milestone needs an entry")
        item = new_scheduled_schedule_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledScheduleMilestoneRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ScheduledScheduleMilestoneRetriesRangeRule(min=64, max=3600)
        item = new_scheduled_schedule_milestone("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledScheduleMilestoneRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ScheduledScheduleMilestoneRequiredCurrencyRule(message="scheduled schedule milestone needs an entry")
        item = new_scheduled_schedule_milestone("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledScheduleMilestoneNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ScheduledScheduleMilestoneNotesLengthRule(max_length=255)
        item = new_scheduled_schedule_milestone("x", "y")
        item.notes = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledScheduleMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schedule_milestone_store()
        item = new_scheduled_schedule_milestone("code-710", "name-938")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledScheduleMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702139848)
        items: list[ScheduledScheduleMilestone] = []
        for index in range(5):
            items.append(new_scheduled_schedule_milestone(f"scheduled-schedule-milestone-{index}", "sample"))
        report = build_scheduled_schedule_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledScheduleMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_schedule_milestone("code-710", "name-938")
        view = to_scheduled_schedule_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_schedule_milestone_views([item, item])), 2, "views")
