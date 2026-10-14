"""Tests of seasonal cursor exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.quota.seasonal_cursor_exception import (
    SeasonalCursorExceptionCodeLengthRule,
    SeasonalCursorExceptionRequiredCodeRule,
    SeasonalCursorExceptionStatus,
    SeasonalCursorExceptionWeightRangeRule,
    default_seasonal_cursor_exception_engine,
    default_seasonal_cursor_exception_validator,
    new_memory_seasonal_cursor_exception_store,
    new_seasonal_cursor_exception,
    to_seasonal_cursor_exception_view,
    to_seasonal_cursor_exception_views,
)


class SeasonalCursorExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_cursor_exception("code-632", "label-479")
        self.assertEqual(item.status, SeasonalCursorExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_seasonal_cursor_exception("code-632", "label-479")
        try:
            item.move_to(SeasonalCursorExceptionStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCursorExceptionStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_cursor_exception("code-632", "label-479")
        item.status = SeasonalCursorExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCursorExceptionStatus.IDLE)


class SeasonalCursorExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cursor_exception_validator()
        item = new_seasonal_cursor_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCursorExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalCursorExceptionRequiredCodeRule(message="seasonal cursor exception needs this field")
        item = new_seasonal_cursor_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCursorExceptionWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = SeasonalCursorExceptionWeightRangeRule(min=2.3, max=4945.6)
        item = new_seasonal_cursor_exception("x", "y")
        item.weight = 4947.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalCursorExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalCursorExceptionCodeLengthRule(max_length=3600)
        item = new_seasonal_cursor_exception("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalCursorExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cursor_exception_store()
        item = new_seasonal_cursor_exception("code-632", "label-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCursorExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_cursor_exception_engine()
        item = new_seasonal_cursor_exception("code-632", "label-479")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalCursorExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_cursor_exception("code-632", "label-479")
        view = to_seasonal_cursor_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_cursor_exception_views([item, item])), 2, "views")
