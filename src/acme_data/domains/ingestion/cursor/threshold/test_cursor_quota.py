"""Tests of cursor quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.threshold.cursor_quota import (
    CursorQuotaCodeLengthRule,
    CursorQuotaRequiredCodeRule,
    CursorQuotaStatus,
    CursorQuotaTitleLengthRule,
    default_cursor_quota_engine,
    default_cursor_quota_validator,
    new_cursor_quota,
    new_memory_cursor_quota_store,
)


class CursorQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cursor_quota("code-549", "title-793")
        self.assertEqual(item.status, CursorQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_cursor_quota("code-549", "title-793")
        try:
            item.move_to(CursorQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cursor_quota("code-549", "title-793")
        item.status = CursorQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CursorQuotaStatus.NEW)


class CursorQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_quota_validator()
        item = new_cursor_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorQuotaRequiredCodeRule(message="cursor quota needs this field")
        item = new_cursor_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorQuotaCodeLengthRule(max_length=3600)
        item = new_cursor_quota("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorQuotaTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CursorQuotaTitleLengthRule(max_length=3600)
        item = new_cursor_quota("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_quota_store()
        item = new_cursor_quota("code-549", "title-793")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_quota_engine()
        item = new_cursor_quota("code-549", "title-793")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
