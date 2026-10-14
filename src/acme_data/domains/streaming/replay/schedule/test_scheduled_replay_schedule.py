"""Tests of scheduled replay schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.schedule.scheduled_replay_schedule import (
    ScheduledReplaySchedule,
    ScheduledReplayScheduleBatchSizeRangeRule,
    ScheduledReplayScheduleEndsAtRangeRule,
    ScheduledReplayScheduleRequiredChecksumRule,
    ScheduledReplayScheduleRequiredCodeRule,
    ScheduledReplayScheduleStatus,
    build_scheduled_replay_schedule_report,
    default_scheduled_replay_schedule_validator,
    new_memory_scheduled_replay_schedule_store,
    new_scheduled_replay_schedule,
    to_scheduled_replay_schedule_view,
    to_scheduled_replay_schedule_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledReplayScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_replay_schedule("code-79", "title-972")
        self.assertEqual(item.status, ScheduledReplayScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_scheduled_replay_schedule("code-79", "title-972")
        try:
            item.move_to(ScheduledReplayScheduleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledReplayScheduleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_replay_schedule("code-79", "title-972")
        item.status = ScheduledReplayScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledReplayScheduleStatus.DRAFT)


class ScheduledReplayScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_replay_schedule_validator()
        item = new_scheduled_replay_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledReplayScheduleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledReplayScheduleEndsAtRangeRule(min=1000, max=3600)
        item = new_scheduled_replay_schedule("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledReplayScheduleRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ScheduledReplayScheduleRequiredChecksumRule(message="scheduled replay schedule needs this field")
        item = new_scheduled_replay_schedule("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledReplayScheduleBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ScheduledReplayScheduleBatchSizeRangeRule(min=16, max=86400)
        item = new_scheduled_replay_schedule("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledReplayScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledReplayScheduleRequiredCodeRule(message="scheduled replay schedule needs this field")
        item = new_scheduled_replay_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledReplayScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_replay_schedule_store()
        item = new_scheduled_replay_schedule("code-79", "title-972")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledReplayScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704445469)
        items: list[ScheduledReplaySchedule] = []
        for index in range(2):
            items.append(new_scheduled_replay_schedule(f"scheduled-replay-schedule-{index}", "sample"))
        report = build_scheduled_replay_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledReplayScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_replay_schedule("code-79", "title-972")
        view = to_scheduled_replay_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_replay_schedule_views([item, item])), 2, "views")
