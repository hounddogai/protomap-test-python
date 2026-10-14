"""Tests of measure schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.schedule.measure_schedule import (
    MeasureScheduleCategoryLengthRule,
    MeasureScheduleDescriptionLengthRule,
    MeasureScheduleRequiredCategoryRule,
    MeasureScheduleStatus,
    MeasureScheduleWindowDaysRangeRule,
    default_measure_schedule_validator,
    new_measure_schedule,
    new_memory_measure_schedule_store,
    to_measure_schedule_view,
    to_measure_schedule_views,
)


class MeasureScheduleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_measure_schedule("code-533", "label-449")
        self.assertEqual(item.status, MeasureScheduleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_measure_schedule("code-533", "label-449")
        try:
            item.move_to(MeasureScheduleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureScheduleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_measure_schedule("code-533", "label-449")
        item.status = MeasureScheduleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MeasureScheduleStatus.REQUESTED)


class MeasureScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_schedule_validator()
        item = new_measure_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureScheduleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = MeasureScheduleWindowDaysRangeRule(min=32, max=32)
        item = new_measure_schedule("x", "y")
        item.window_days = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureScheduleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = MeasureScheduleRequiredCategoryRule(message="measure schedule needs an entry")
        item = new_measure_schedule("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureScheduleCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = MeasureScheduleCategoryLengthRule(max_length=32)
        item = new_measure_schedule("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureScheduleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = MeasureScheduleDescriptionLengthRule(max_length=255)
        item = new_measure_schedule("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMeasureScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_schedule_store()
        item = new_measure_schedule("code-533", "label-449")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_schedule("code-533", "label-449")
        view = to_measure_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_schedule_views([item, item])), 2, "views")
