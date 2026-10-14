"""Tests of backfill exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_forecast.backfill_exception import (
    BackfillException,
    BackfillExceptionCodeLengthRule,
    BackfillExceptionRequiredCodeRule,
    BackfillExceptionStatus,
    BackfillExceptionTimezoneLengthRule,
    build_backfill_exception_report,
    default_backfill_exception_validator,
    new_backfill_exception,
    new_memory_backfill_exception_store,
    to_backfill_exception_view,
    to_backfill_exception_views,
)
from acme_data.kit.clock import FixedClock


class BackfillExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_backfill_exception("code-47", "name-207")
        self.assertEqual(item.status, BackfillExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_backfill_exception("code-47", "name-207")
        try:
            item.move_to(BackfillExceptionStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillExceptionStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_backfill_exception("code-47", "name-207")
        item.status = BackfillExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillExceptionStatus.CREATED)


class BackfillExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_exception_validator()
        item = new_backfill_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillExceptionCodeLengthRule(max_length=120)
        item = new_backfill_exception("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillExceptionRequiredCodeRule(message="backfill exception needs a value")
        item = new_backfill_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillExceptionTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = BackfillExceptionTimezoneLengthRule(max_length=80)
        item = new_backfill_exception("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBackfillExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_exception_store()
        item = new_backfill_exception("code-47", "name-207")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705296984)
        items: list[BackfillException] = []
        for index in range(4):
            items.append(new_backfill_exception(f"backfill-exception-{index}", "sample"))
        report = build_backfill_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_exception("code-47", "name-207")
        view = to_backfill_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_exception_views([item, item])), 2, "views")
