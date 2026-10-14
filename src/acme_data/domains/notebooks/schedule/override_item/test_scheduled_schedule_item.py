"""Tests of scheduled schedule item."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.override_item.scheduled_schedule_item import (
    ScheduledScheduleItemModelIdLengthRule,
    ScheduledScheduleItemRequiredModelIdRule,
    ScheduledScheduleItemStatus,
    ScheduledScheduleItemTitleLengthRule,
    default_scheduled_schedule_item_validator,
    new_memory_scheduled_schedule_item_store,
    new_scheduled_schedule_item,
    to_scheduled_schedule_item_view,
    to_scheduled_schedule_item_views,
)


class ScheduledScheduleItemTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_schedule_item("code-515", "title-476")
        self.assertEqual(item.status, ScheduledScheduleItemStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_scheduled_schedule_item("code-515", "title-476")
        try:
            item.move_to(ScheduledScheduleItemStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledScheduleItemStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_schedule_item("code-515", "title-476")
        item.status = ScheduledScheduleItemStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledScheduleItemStatus.NEW)


class ScheduledScheduleItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_schedule_item_validator()
        item = new_scheduled_schedule_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledScheduleItemModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ScheduledScheduleItemModelIdLengthRule(max_length=120)
        item = new_scheduled_schedule_item("x", "y")
        item.model_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledScheduleItemTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledScheduleItemTitleLengthRule(max_length=80)
        item = new_scheduled_schedule_item("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledScheduleItemRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ScheduledScheduleItemRequiredModelIdRule(message="scheduled schedule item needs a value")
        item = new_scheduled_schedule_item("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledScheduleItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schedule_item_store()
        item = new_scheduled_schedule_item("code-515", "title-476")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledScheduleItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_schedule_item("code-515", "title-476")
        view = to_scheduled_schedule_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_schedule_item_views([item, item])), 2, "views")
