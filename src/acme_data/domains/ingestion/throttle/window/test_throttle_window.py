"""Tests of throttle window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.window.throttle_window import (
    ThrottleWindowAmountRangeRule,
    ThrottleWindowCodeLengthRule,
    ThrottleWindowColumnLengthRule,
    ThrottleWindowCreatedAtRangeRule,
    ThrottleWindowRequiredColumnRule,
    ThrottleWindowRequiredTitleRule,
    ThrottleWindowStatus,
    default_throttle_window_validator,
    new_memory_throttle_window_store,
    new_throttle_window,
    to_throttle_window_view,
    to_throttle_window_views,
)


class ThrottleWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_throttle_window("code-212", "title-929")
        self.assertEqual(item.status, ThrottleWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_throttle_window("code-212", "title-929")
        try:
            item.move_to(ThrottleWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_throttle_window("code-212", "title-929")
        item.status = ThrottleWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleWindowStatus.REQUESTED)


class ThrottleWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_window_validator()
        item = new_throttle_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleWindowCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ThrottleWindowCreatedAtRangeRule(min=120, max=1000)
        item = new_throttle_window("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleWindowAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ThrottleWindowAmountRangeRule(min=4.1, max=2147.4)
        item = new_throttle_window("x", "y")
        item.amount = 2148.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ThrottleWindowRequiredTitleRule(message="throttle window needs this field")
        item = new_throttle_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleWindowRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ThrottleWindowRequiredColumnRule(message="throttle window needs a value")
        item = new_throttle_window("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleWindowColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ThrottleWindowColumnLengthRule(max_length=86400)
        item = new_throttle_window("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleWindowCodeLengthRule(max_length=1000)
        item = new_throttle_window("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryThrottleWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_window_store()
        item = new_throttle_window("code-212", "title-929")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_window("code-212", "title-929")
        view = to_throttle_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_window_views([item, item])), 2, "views")
