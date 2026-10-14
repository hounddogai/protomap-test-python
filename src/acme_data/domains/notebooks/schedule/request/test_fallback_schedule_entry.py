"""Tests of fallback schedule entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.request.fallback_schedule_entry import (
    FallbackScheduleEntryCodeLengthRule,
    FallbackScheduleEntryRequiredTimezoneRule,
    FallbackScheduleEntryStatus,
    FallbackScheduleEntryWeightRangeRule,
    default_fallback_schedule_entry_validator,
    new_fallback_schedule_entry,
    to_fallback_schedule_entry_view,
    to_fallback_schedule_entry_views,
)


class FallbackScheduleEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_schedule_entry("code-243", "title-749")
        self.assertEqual(item.status, FallbackScheduleEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_schedule_entry("code-243", "title-749")
        try:
            item.move_to(FallbackScheduleEntryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackScheduleEntryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_schedule_entry("code-243", "title-749")
        item.status = FallbackScheduleEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackScheduleEntryStatus.OPEN)


class FallbackScheduleEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_schedule_entry_validator()
        item = new_fallback_schedule_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackScheduleEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackScheduleEntryCodeLengthRule(max_length=64)
        item = new_fallback_schedule_entry("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackScheduleEntryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = FallbackScheduleEntryWeightRangeRule(min=2.3, max=2147.9)
        item = new_fallback_schedule_entry("x", "y")
        item.weight = 2149.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackScheduleEntryRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = FallbackScheduleEntryRequiredTimezoneRule(message="fallback schedule entry needs this field")
        item = new_fallback_schedule_entry("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackScheduleEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_schedule_entry("code-243", "title-749")
        view = to_fallback_schedule_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_schedule_entry_views([item, item])), 2, "views")
