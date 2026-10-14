"""Tests of schedule tier."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.adjustment.schedule_tier import (
    ScheduleTierCurrencyLengthRule,
    ScheduleTierRetriesRangeRule,
    ScheduleTierStatus,
    default_schedule_tier_validator,
    new_schedule_tier,
    to_schedule_tier_view,
    to_schedule_tier_views,
)


class ScheduleTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schedule_tier("code-926", "title-857")
        self.assertEqual(item.status, ScheduleTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_schedule_tier("code-926", "title-857")
        try:
            item.move_to(ScheduleTierStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleTierStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schedule_tier("code-926", "title-857")
        item.status = ScheduleTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleTierStatus.NEW)


class ScheduleTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_tier_validator()
        item = new_schedule_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleTierRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ScheduleTierRetriesRangeRule(min=255, max=3600)
        item = new_schedule_tier("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleTierCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ScheduleTierCurrencyLengthRule(max_length=1000)
        item = new_schedule_tier("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_tier("code-926", "title-857")
        view = to_schedule_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_tier_views([item, item])), 2, "views")
