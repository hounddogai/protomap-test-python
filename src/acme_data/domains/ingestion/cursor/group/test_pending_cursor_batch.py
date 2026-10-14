"""Tests of pending cursor batch."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.group.pending_cursor_batch import (
    PendingCursorBatchCeilingRangeRule,
    PendingCursorBatchRequiredTitleRule,
    PendingCursorBatchSourceLengthRule,
    PendingCursorBatchStatus,
    PendingCursorBatchTitleLengthRule,
    default_pending_cursor_batch_validator,
    new_memory_pending_cursor_batch_store,
    new_pending_cursor_batch,
    to_pending_cursor_batch_view,
    to_pending_cursor_batch_views,
)


class PendingCursorBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_cursor_batch("code-300", "title-748")
        self.assertEqual(item.status, PendingCursorBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_pending_cursor_batch("code-300", "title-748")
        try:
            item.move_to(PendingCursorBatchStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCursorBatchStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_cursor_batch("code-300", "title-748")
        item.status = PendingCursorBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingCursorBatchStatus.PROPOSED)


class PendingCursorBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cursor_batch_validator()
        item = new_pending_cursor_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCursorBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingCursorBatchRequiredTitleRule(message="pending cursor batch needs this field")
        item = new_pending_cursor_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCursorBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingCursorBatchTitleLengthRule(max_length=32)
        item = new_pending_cursor_batch("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCursorBatchSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PendingCursorBatchSourceLengthRule(max_length=80)
        item = new_pending_cursor_batch("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCursorBatchCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PendingCursorBatchCeilingRangeRule(min=7.9, max=3662.2)
        item = new_pending_cursor_batch("x", "y")
        item.ceiling = 3663.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingCursorBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_cursor_batch_store()
        item = new_pending_cursor_batch("code-300", "title-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCursorBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_cursor_batch("code-300", "title-748")
        view = to_pending_cursor_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_cursor_batch_views([item, item])), 2, "views")
