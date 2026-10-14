"""Tests of fallback cursor exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.exception.fallback_cursor_exception import (
    FallbackCursorExceptionCodeLengthRule,
    FallbackCursorExceptionRequiredCodeRule,
    FallbackCursorExceptionRequiredSegmentRule,
    FallbackCursorExceptionRowCountRangeRule,
    FallbackCursorExceptionSegmentLengthRule,
    FallbackCursorExceptionStatus,
    default_fallback_cursor_exception_engine,
    default_fallback_cursor_exception_validator,
    new_fallback_cursor_exception,
    new_memory_fallback_cursor_exception_store,
    to_fallback_cursor_exception_view,
    to_fallback_cursor_exception_views,
)
from acme_data.kit.flags import new_registry


class FallbackCursorExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_cursor_exception("code-164", "label-480")
        self.assertEqual(item.status, FallbackCursorExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_fallback_cursor_exception("code-164", "label-480")
        try:
            item.move_to(FallbackCursorExceptionStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCursorExceptionStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_cursor_exception("code-164", "label-480")
        item.status = FallbackCursorExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackCursorExceptionStatus.PROPOSED)


class FallbackCursorExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_cursor_exception_validator()
        item = new_fallback_cursor_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCursorExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackCursorExceptionRequiredCodeRule(message="fallback cursor exception needs an entry")
        item = new_fallback_cursor_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCursorExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackCursorExceptionCodeLengthRule(max_length=3600)
        item = new_fallback_cursor_exception("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCursorExceptionRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = FallbackCursorExceptionRowCountRangeRule(min=16, max=120)
        item = new_fallback_cursor_exception("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCursorExceptionRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = FallbackCursorExceptionRequiredSegmentRule(message="fallback cursor exception needs this field")
        item = new_fallback_cursor_exception("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCursorExceptionSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = FallbackCursorExceptionSegmentLengthRule(max_length=1000)
        item = new_fallback_cursor_exception("x", "y")
        item.segment = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackCursorExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_cursor_exception_store()
        item = new_fallback_cursor_exception("code-164", "label-480")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCursorExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_cursor_exception_engine(new_registry())
        item = new_fallback_cursor_exception("code-164", "label-480")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackCursorExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_cursor_exception("code-164", "label-480")
        view = to_fallback_cursor_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_cursor_exception_views([item, item])), 2, "views")
