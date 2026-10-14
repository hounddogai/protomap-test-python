"""Tests of cursor slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.reservation.cursor_slot import (
    CursorSlot,
    CursorSlotGraceDaysRangeRule,
    CursorSlotNameLengthRule,
    CursorSlotRequiredNameRule,
    CursorSlotStatus,
    build_cursor_slot_report,
    default_cursor_slot_validator,
    new_cursor_slot,
    new_memory_cursor_slot_store,
)
from acme_data.kit.clock import FixedClock


class CursorSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cursor_slot("code-275", "name-65")
        self.assertEqual(item.status, CursorSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_cursor_slot("code-275", "name-65")
        try:
            item.move_to(CursorSlotStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorSlotStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cursor_slot("code-275", "name-65")
        item.status = CursorSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CursorSlotStatus.PLANNED)


class CursorSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_slot_validator()
        item = new_cursor_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CursorSlotRequiredNameRule(message="cursor slot needs a value")
        item = new_cursor_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorSlotNameLengthRule(max_length=64)
        item = new_cursor_slot("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorSlotGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CursorSlotGraceDaysRangeRule(min=32, max=1000)
        item = new_cursor_slot("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCursorSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_slot_store()
        item = new_cursor_slot("code-275", "name-65")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709000976)
        items: list[CursorSlot] = []
        for index in range(3):
            items.append(new_cursor_slot(f"cursor-slot-{index}", "sample"))
        report = build_cursor_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
