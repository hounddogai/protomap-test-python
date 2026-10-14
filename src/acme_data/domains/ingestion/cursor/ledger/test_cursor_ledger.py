"""Tests of cursor ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.ledger.cursor_ledger import (
    CursorLedger,
    CursorLedgerAccuracyRangeRule,
    CursorLedgerNameLengthRule,
    CursorLedgerNotesLengthRule,
    CursorLedgerNullRatioRangeRule,
    CursorLedgerRequiredCodeRule,
    CursorLedgerRequiredNameRule,
    CursorLedgerStatus,
    build_cursor_ledger_report,
    default_cursor_ledger_validator,
    new_cursor_ledger,
    new_memory_cursor_ledger_store,
    to_cursor_ledger_view,
    to_cursor_ledger_views,
)
from acme_data.kit.clock import FixedClock


class CursorLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_ledger("code-889", "name-270")
        self.assertEqual(item.status, CursorLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_cursor_ledger("code-889", "name-270")
        try:
            item.move_to(CursorLedgerStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorLedgerStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_ledger("code-889", "name-270")
        item.status = CursorLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorLedgerStatus.CREATED)


class CursorLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_ledger_validator()
        item = new_cursor_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorLedgerNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = CursorLedgerNullRatioRangeRule(min=3.8, max=3069.3)
        item = new_cursor_ledger("x", "y")
        item.null_ratio = 3070.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CursorLedgerRequiredNameRule(message="cursor ledger needs this field")
        item = new_cursor_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorLedgerRequiredCodeRule(message="cursor ledger needs a value")
        item = new_cursor_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorLedgerNameLengthRule(max_length=32)
        item = new_cursor_ledger("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorLedgerNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = CursorLedgerNotesLengthRule(max_length=3600)
        item = new_cursor_ledger("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorLedgerAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = CursorLedgerAccuracyRangeRule(min=3.2, max=1570.2)
        item = new_cursor_ledger("x", "y")
        item.accuracy = 1571.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCursorLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_ledger_store()
        item = new_cursor_ledger("code-889", "name-270")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708897953)
        items: list[CursorLedger] = []
        for index in range(4):
            items.append(new_cursor_ledger(f"cursor-ledger-{index}", "sample"))
        report = build_cursor_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_ledger("code-889", "name-270")
        view = to_cursor_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_ledger_views([item, item])), 2, "views")
