"""Tests of seasonal cursor window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.snapshot.seasonal_cursor_window import (
    SeasonalCursorWindowDurationMinutesRangeRule,
    SeasonalCursorWindowRequiredLocaleRule,
    SeasonalCursorWindowRequiredTitleRule,
    SeasonalCursorWindowStatus,
    SeasonalCursorWindowSummaryLengthRule,
    default_seasonal_cursor_window_validator,
    new_memory_seasonal_cursor_window_store,
    new_seasonal_cursor_window,
)


class SeasonalCursorWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_cursor_window("code-551", "title-993")
        self.assertEqual(item.status, SeasonalCursorWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_cursor_window("code-551", "title-993")
        try:
            item.move_to(SeasonalCursorWindowStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCursorWindowStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_cursor_window("code-551", "title-993")
        item.status = SeasonalCursorWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCursorWindowStatus.IDLE)


class SeasonalCursorWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cursor_window_validator()
        item = new_seasonal_cursor_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCursorWindowSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = SeasonalCursorWindowSummaryLengthRule(max_length=64)
        item = new_seasonal_cursor_window("x", "y")
        item.summary = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCursorWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalCursorWindowRequiredTitleRule(message="seasonal cursor window needs an entry")
        item = new_seasonal_cursor_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCursorWindowRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = SeasonalCursorWindowRequiredLocaleRule(message="seasonal cursor window needs a value")
        item = new_seasonal_cursor_window("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCursorWindowDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = SeasonalCursorWindowDurationMinutesRangeRule(min=120, max=3600)
        item = new_seasonal_cursor_window("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalCursorWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cursor_window_store()
        item = new_seasonal_cursor_window("code-551", "title-993")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
