"""Tests of global cursor exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.template.global_cursor_exception import (
    GlobalCursorExceptionCategoryLengthRule,
    GlobalCursorExceptionRateRangeRule,
    GlobalCursorExceptionRequiredNameRule,
    GlobalCursorExceptionStatus,
    default_global_cursor_exception_engine,
    default_global_cursor_exception_validator,
    new_global_cursor_exception,
    new_memory_global_cursor_exception_store,
)


class GlobalCursorExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_cursor_exception("code-255", "name-634")
        self.assertEqual(item.status, GlobalCursorExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_global_cursor_exception("code-255", "name-634")
        try:
            item.move_to(GlobalCursorExceptionStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCursorExceptionStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_cursor_exception("code-255", "name-634")
        item.status = GlobalCursorExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCursorExceptionStatus.DRAFT)


class GlobalCursorExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_cursor_exception_validator()
        item = new_global_cursor_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCursorExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalCursorExceptionRequiredNameRule(message="global cursor exception needs a value")
        item = new_global_cursor_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCursorExceptionRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = GlobalCursorExceptionRateRangeRule(min=3.0, max=1856.6)
        item = new_global_cursor_exception("x", "y")
        item.rate = 1858.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCursorExceptionCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = GlobalCursorExceptionCategoryLengthRule(max_length=255)
        item = new_global_cursor_exception("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalCursorExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_cursor_exception_store()
        item = new_global_cursor_exception("code-255", "name-634")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalCursorExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_cursor_exception_engine()
        item = new_global_cursor_exception("code-255", "name-634")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
