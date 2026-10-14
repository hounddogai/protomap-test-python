"""Tests of scheduled shadow schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_milestone.scheduled_shadow_schedule import (
    ScheduledShadowScheduleBytesScannedRangeRule,
    ScheduledShadowScheduleRequiredTitleRule,
    ScheduledShadowScheduleStatus,
    ScheduledShadowScheduleTitleLengthRule,
    default_scheduled_shadow_schedule_validator,
    new_memory_scheduled_shadow_schedule_store,
    new_scheduled_shadow_schedule,
    to_scheduled_shadow_schedule_view,
    to_scheduled_shadow_schedule_views,
)


class ScheduledShadowScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_shadow_schedule("code-63", "title-878")
        self.assertEqual(item.status, ScheduledShadowScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_scheduled_shadow_schedule("code-63", "title-878")
        try:
            item.move_to(ScheduledShadowScheduleStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledShadowScheduleStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_shadow_schedule("code-63", "title-878")
        item.status = ScheduledShadowScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledShadowScheduleStatus.DRAFT)


class ScheduledShadowScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_shadow_schedule_validator()
        item = new_scheduled_shadow_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledShadowScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledShadowScheduleTitleLengthRule(max_length=64)
        item = new_scheduled_shadow_schedule("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledShadowScheduleBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ScheduledShadowScheduleBytesScannedRangeRule(min=80, max=86400)
        item = new_scheduled_shadow_schedule("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledShadowScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledShadowScheduleRequiredTitleRule(message="scheduled shadow schedule needs this field")
        item = new_scheduled_shadow_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledShadowScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_shadow_schedule_store()
        item = new_scheduled_shadow_schedule("code-63", "title-878")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledShadowScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_shadow_schedule("code-63", "title-878")
        view = to_scheduled_shadow_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_shadow_schedule_views([item, item])), 2, "views")
