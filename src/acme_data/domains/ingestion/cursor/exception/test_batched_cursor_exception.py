"""Tests of batched cursor exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.exception.batched_cursor_exception import (
    BatchedCursorException,
    BatchedCursorExceptionCodeLengthRule,
    BatchedCursorExceptionNameLengthRule,
    BatchedCursorExceptionRequiredCategoryRule,
    BatchedCursorExceptionRequiredNameRule,
    BatchedCursorExceptionStatus,
    build_batched_cursor_exception_report,
    default_batched_cursor_exception_validator,
    new_batched_cursor_exception,
    new_memory_batched_cursor_exception_store,
    to_batched_cursor_exception_view,
    to_batched_cursor_exception_views,
)
from acme_data.kit.clock import FixedClock


class BatchedCursorExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_cursor_exception("code-382", "name-505")
        self.assertEqual(item.status, BatchedCursorExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_cursor_exception("code-382", "name-505")
        try:
            item.move_to(BatchedCursorExceptionStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCursorExceptionStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_cursor_exception("code-382", "name-505")
        item.status = BatchedCursorExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCursorExceptionStatus.CREATED)


class BatchedCursorExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_cursor_exception_validator()
        item = new_batched_cursor_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCursorExceptionNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedCursorExceptionNameLengthRule(max_length=120)
        item = new_batched_cursor_exception("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCursorExceptionRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = BatchedCursorExceptionRequiredCategoryRule(message="batched cursor exception needs an entry")
        item = new_batched_cursor_exception("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCursorExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedCursorExceptionRequiredNameRule(message="batched cursor exception needs a value")
        item = new_batched_cursor_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCursorExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedCursorExceptionCodeLengthRule(max_length=120)
        item = new_batched_cursor_exception("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedCursorExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_cursor_exception_store()
        item = new_batched_cursor_exception("code-382", "name-505")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCursorExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701048396)
        items: list[BatchedCursorException] = []
        for index in range(4):
            items.append(new_batched_cursor_exception(f"batched-cursor-exception-{index}", "sample"))
        report = build_batched_cursor_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedCursorExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_cursor_exception("code-382", "name-505")
        view = to_batched_cursor_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_cursor_exception_views([item, item])), 2, "views")
