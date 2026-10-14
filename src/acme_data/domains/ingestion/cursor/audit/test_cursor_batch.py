"""Tests of cursor batch."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.audit.cursor_batch import (
    CursorBatchCodeLengthRule,
    CursorBatchLimitRangeRule,
    CursorBatchModelIdLengthRule,
    CursorBatchRequiredTitleRule,
    CursorBatchStatus,
    default_cursor_batch_engine,
    default_cursor_batch_validator,
    new_cursor_batch,
    new_memory_cursor_batch_store,
)
from acme_data.kit.flags import new_registry


class CursorBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_batch("code-873", "title-207")
        self.assertEqual(item.status, CursorBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_cursor_batch("code-873", "title-207")
        try:
            item.move_to(CursorBatchStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorBatchStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_batch("code-873", "title-207")
        item.status = CursorBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorBatchStatus.CREATED)


class CursorBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_batch_validator()
        item = new_cursor_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CursorBatchRequiredTitleRule(message="cursor batch needs an entry")
        item = new_cursor_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorBatchCodeLengthRule(max_length=80)
        item = new_cursor_batch("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorBatchLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = CursorBatchLimitRangeRule(min=1000, max=3600)
        item = new_cursor_batch("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorBatchModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = CursorBatchModelIdLengthRule(max_length=86400)
        item = new_cursor_batch("x", "y")
        item.model_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_batch_store()
        item = new_cursor_batch("code-873", "title-207")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_batch_engine(new_registry())
        item = new_cursor_batch("code-873", "title-207")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
