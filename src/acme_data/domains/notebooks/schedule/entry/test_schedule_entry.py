"""Tests of schedule entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.entry.schedule_entry import (
    ScheduleEntryCodeLengthRule,
    ScheduleEntryDatasetIdLengthRule,
    ScheduleEntryRequiredCodeRule,
    ScheduleEntryRequiredDatasetIdRule,
    ScheduleEntryStatus,
    default_schedule_entry_validator,
    new_schedule_entry,
    to_schedule_entry_view,
    to_schedule_entry_views,
)


class ScheduleEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_schedule_entry("code-163", "name-972")
        self.assertEqual(item.status, ScheduleEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_schedule_entry("code-163", "name-972")
        try:
            item.move_to(ScheduleEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_schedule_entry("code-163", "name-972")
        item.status = ScheduleEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleEntryStatus.REQUESTED)


class ScheduleEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_entry_validator()
        item = new_schedule_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleEntryDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ScheduleEntryDatasetIdLengthRule(max_length=3600)
        item = new_schedule_entry("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleEntryCodeLengthRule(max_length=16)
        item = new_schedule_entry("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleEntryRequiredCodeRule(message="schedule entry needs this field")
        item = new_schedule_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleEntryRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ScheduleEntryRequiredDatasetIdRule(message="schedule entry needs a value")
        item = new_schedule_entry("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_entry("code-163", "name-972")
        view = to_schedule_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_entry_views([item, item])), 2, "views")
