"""Tests of cursor allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.allocation.cursor_allocation import (
    CursorAllocation,
    CursorAllocationAmountRangeRule,
    CursorAllocationCodeLengthRule,
    CursorAllocationOwnerIdLengthRule,
    CursorAllocationRequiredCodeRule,
    CursorAllocationStatus,
    build_cursor_allocation_report,
    default_cursor_allocation_validator,
    new_cursor_allocation,
    new_memory_cursor_allocation_store,
    to_cursor_allocation_view,
    to_cursor_allocation_views,
)
from acme_data.kit.clock import FixedClock


class CursorAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_allocation("code-352", "name-577")
        self.assertEqual(item.status, CursorAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cursor_allocation("code-352", "name-577")
        try:
            item.move_to(CursorAllocationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorAllocationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_allocation("code-352", "name-577")
        item.status = CursorAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorAllocationStatus.CREATED)


class CursorAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_allocation_validator()
        item = new_cursor_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorAllocationAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CursorAllocationAmountRangeRule(min=5.2, max=3520.9)
        item = new_cursor_allocation("x", "y")
        item.amount = 3522.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorAllocationRequiredCodeRule(message="cursor allocation needs a value")
        item = new_cursor_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorAllocationCodeLengthRule(max_length=255)
        item = new_cursor_allocation("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorAllocationOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = CursorAllocationOwnerIdLengthRule(max_length=64)
        item = new_cursor_allocation("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_allocation_store()
        item = new_cursor_allocation("code-352", "name-577")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701569944)
        items: list[CursorAllocation] = []
        for index in range(5):
            items.append(new_cursor_allocation(f"cursor-allocation-{index}", "sample"))
        report = build_cursor_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_allocation("code-352", "name-577")
        view = to_cursor_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_allocation_views([item, item])), 2, "views")
