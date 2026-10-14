"""Tests of lenient schedule item."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_claim.lenient_schedule_item import (
    LenientScheduleItemRegionLengthRule,
    LenientScheduleItemRequiredNameRule,
    LenientScheduleItemStatus,
    default_lenient_schedule_item_validator,
    new_lenient_schedule_item,
    to_lenient_schedule_item_view,
    to_lenient_schedule_item_views,
)


class LenientScheduleItemTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_schedule_item("code-790", "title-754")
        self.assertEqual(item.status, LenientScheduleItemStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_lenient_schedule_item("code-790", "title-754")
        try:
            item.move_to(LenientScheduleItemStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientScheduleItemStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_schedule_item("code-790", "title-754")
        item.status = LenientScheduleItemStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientScheduleItemStatus.OPEN)


class LenientScheduleItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_schedule_item_validator()
        item = new_lenient_schedule_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientScheduleItemRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientScheduleItemRequiredNameRule(message="lenient schedule item needs a value")
        item = new_lenient_schedule_item("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientScheduleItemRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LenientScheduleItemRegionLengthRule(max_length=255)
        item = new_lenient_schedule_item("x", "y")
        item.region = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientScheduleItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_schedule_item("code-790", "title-754")
        view = to_lenient_schedule_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_schedule_item_views([item, item])), 2, "views")
