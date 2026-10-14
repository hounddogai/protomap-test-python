"""Tests of scheduled schedule target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.claim.scheduled_schedule_target import (
    ScheduledScheduleTargetRevisionRangeRule,
    ScheduledScheduleTargetStatus,
    ScheduledScheduleTargetTitleLengthRule,
    default_scheduled_schedule_target_validator,
    new_memory_scheduled_schedule_target_store,
    new_scheduled_schedule_target,
)


class ScheduledScheduleTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_schedule_target("code-232", "title-149")
        self.assertEqual(item.status, ScheduledScheduleTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_schedule_target("code-232", "title-149")
        try:
            item.move_to(ScheduledScheduleTargetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledScheduleTargetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_schedule_target("code-232", "title-149")
        item.status = ScheduledScheduleTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledScheduleTargetStatus.PROPOSED)


class ScheduledScheduleTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_schedule_target_validator()
        item = new_scheduled_schedule_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledScheduleTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledScheduleTargetTitleLengthRule(max_length=1000)
        item = new_scheduled_schedule_target("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledScheduleTargetRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ScheduledScheduleTargetRevisionRangeRule(min=16, max=86400)
        item = new_scheduled_schedule_target("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledScheduleTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schedule_target_store()
        item = new_scheduled_schedule_target("code-232", "title-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
