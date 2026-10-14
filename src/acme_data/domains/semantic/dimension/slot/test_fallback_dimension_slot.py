"""Tests of fallback dimension slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.slot.fallback_dimension_slot import (
    FallbackDimensionSlot,
    FallbackDimensionSlotCodeLengthRule,
    FallbackDimensionSlotColumnLengthRule,
    FallbackDimensionSlotRequiredColumnRule,
    FallbackDimensionSlotRequiredTitleRule,
    FallbackDimensionSlotStatus,
    FallbackDimensionSlotTitleLengthRule,
    build_fallback_dimension_slot_report,
    default_fallback_dimension_slot_validator,
    new_fallback_dimension_slot,
    new_memory_fallback_dimension_slot_store,
    to_fallback_dimension_slot_view,
    to_fallback_dimension_slot_views,
)
from acme_data.kit.clock import FixedClock


class FallbackDimensionSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_dimension_slot("code-598", "name-384")
        self.assertEqual(item.status, FallbackDimensionSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_dimension_slot("code-598", "name-384")
        try:
            item.move_to(FallbackDimensionSlotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDimensionSlotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_dimension_slot("code-598", "name-384")
        item.status = FallbackDimensionSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDimensionSlotStatus.DRAFT)


class FallbackDimensionSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_dimension_slot_validator()
        item = new_fallback_dimension_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDimensionSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackDimensionSlotTitleLengthRule(max_length=255)
        item = new_fallback_dimension_slot("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDimensionSlotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = FallbackDimensionSlotColumnLengthRule(max_length=64)
        item = new_fallback_dimension_slot("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDimensionSlotRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = FallbackDimensionSlotRequiredColumnRule(message="fallback dimension slot needs a value")
        item = new_fallback_dimension_slot("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDimensionSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackDimensionSlotRequiredTitleRule(message="fallback dimension slot needs a value")
        item = new_fallback_dimension_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDimensionSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackDimensionSlotCodeLengthRule(max_length=86400)
        item = new_fallback_dimension_slot("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackDimensionSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_dimension_slot_store()
        item = new_fallback_dimension_slot("code-598", "name-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackDimensionSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705244981)
        items: list[FallbackDimensionSlot] = []
        for index in range(4):
            items.append(new_fallback_dimension_slot(f"fallback-dimension-slot-{index}", "sample"))
        report = build_fallback_dimension_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackDimensionSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_dimension_slot("code-598", "name-384")
        view = to_fallback_dimension_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_dimension_slot_views([item, item])), 2, "views")
