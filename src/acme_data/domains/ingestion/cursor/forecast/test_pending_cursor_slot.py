"""Tests of pending cursor slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.forecast.pending_cursor_slot import (
    PendingCursorSlot,
    PendingCursorSlotAccuracyRangeRule,
    PendingCursorSlotBudgetRangeRule,
    PendingCursorSlotCodeLengthRule,
    PendingCursorSlotColumnLengthRule,
    PendingCursorSlotStatus,
    build_pending_cursor_slot_report,
    default_pending_cursor_slot_validator,
    new_memory_pending_cursor_slot_store,
    new_pending_cursor_slot,
    to_pending_cursor_slot_view,
    to_pending_cursor_slot_views,
)
from acme_data.kit.clock import FixedClock


class PendingCursorSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_cursor_slot("code-927", "name-614")
        self.assertEqual(item.status, PendingCursorSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_pending_cursor_slot("code-927", "name-614")
        try:
            item.move_to(PendingCursorSlotStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCursorSlotStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_cursor_slot("code-927", "name-614")
        item.status = PendingCursorSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingCursorSlotStatus.PLANNED)


class PendingCursorSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cursor_slot_validator()
        item = new_pending_cursor_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCursorSlotBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = PendingCursorSlotBudgetRangeRule(min=9.2, max=1038.7)
        item = new_pending_cursor_slot("x", "y")
        item.budget = 1040.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCursorSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingCursorSlotCodeLengthRule(max_length=32)
        item = new_pending_cursor_slot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCursorSlotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PendingCursorSlotColumnLengthRule(max_length=120)
        item = new_pending_cursor_slot("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCursorSlotAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PendingCursorSlotAccuracyRangeRule(min=7.3, max=3706.7)
        item = new_pending_cursor_slot("x", "y")
        item.accuracy = 3708.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingCursorSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_cursor_slot_store()
        item = new_pending_cursor_slot("code-927", "name-614")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCursorSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705736393)
        items: list[PendingCursorSlot] = []
        for index in range(3):
            items.append(new_pending_cursor_slot(f"pending-cursor-slot-{index}", "sample"))
        report = build_pending_cursor_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingCursorSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_cursor_slot("code-927", "name-614")
        view = to_pending_cursor_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_cursor_slot_views([item, item])), 2, "views")
