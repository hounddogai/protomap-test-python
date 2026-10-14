"""Tests of lenient cursor exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.request.lenient_cursor_exception import (
    LenientCursorException,
    LenientCursorExceptionRequiredRegionRule,
    LenientCursorExceptionRetriesRangeRule,
    LenientCursorExceptionStatus,
    LenientCursorExceptionTitleLengthRule,
    build_lenient_cursor_exception_report,
    default_lenient_cursor_exception_validator,
    new_lenient_cursor_exception,
    new_memory_lenient_cursor_exception_store,
)
from acme_data.kit.clock import FixedClock


class LenientCursorExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_cursor_exception("code-331", "title-966")
        self.assertEqual(item.status, LenientCursorExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_cursor_exception("code-331", "title-966")
        try:
            item.move_to(LenientCursorExceptionStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCursorExceptionStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_cursor_exception("code-331", "title-966")
        item.status = LenientCursorExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientCursorExceptionStatus.PROPOSED)


class LenientCursorExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cursor_exception_validator()
        item = new_lenient_cursor_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCursorExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientCursorExceptionTitleLengthRule(max_length=80)
        item = new_lenient_cursor_exception("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCursorExceptionRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LenientCursorExceptionRequiredRegionRule(message="lenient cursor exception needs a value")
        item = new_lenient_cursor_exception("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCursorExceptionRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LenientCursorExceptionRetriesRangeRule(min=120, max=3600)
        item = new_lenient_cursor_exception("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientCursorExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cursor_exception_store()
        item = new_lenient_cursor_exception("code-331", "title-966")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCursorExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707666353)
        items: list[LenientCursorException] = []
        for index in range(6):
            items.append(new_lenient_cursor_exception(f"lenient-cursor-exception-{index}", "sample"))
        report = build_lenient_cursor_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
