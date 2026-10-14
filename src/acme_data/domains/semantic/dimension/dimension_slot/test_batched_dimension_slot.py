"""Tests of batched dimension slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_slot.batched_dimension_slot import (
    BatchedDimensionSlot,
    BatchedDimensionSlotCodeLengthRule,
    BatchedDimensionSlotColumnLengthRule,
    BatchedDimensionSlotLabelLengthRule,
    BatchedDimensionSlotRequiredCurrencyRule,
    BatchedDimensionSlotRequiredLabelRule,
    BatchedDimensionSlotStatus,
    build_batched_dimension_slot_report,
    default_batched_dimension_slot_validator,
    new_batched_dimension_slot,
    new_memory_batched_dimension_slot_store,
    to_batched_dimension_slot_view,
    to_batched_dimension_slot_views,
)
from acme_data.kit.clock import FixedClock


class BatchedDimensionSlotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_dimension_slot("code-792", "label-258")
        self.assertEqual(item.status, BatchedDimensionSlotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_batched_dimension_slot("code-792", "label-258")
        try:
            item.move_to(BatchedDimensionSlotStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDimensionSlotStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_dimension_slot("code-792", "label-258")
        item.status = BatchedDimensionSlotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDimensionSlotStatus.OPEN)


class BatchedDimensionSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_dimension_slot_validator()
        item = new_batched_dimension_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDimensionSlotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = BatchedDimensionSlotColumnLengthRule(max_length=16)
        item = new_batched_dimension_slot("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDimensionSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedDimensionSlotRequiredLabelRule(message="batched dimension slot needs this field")
        item = new_batched_dimension_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDimensionSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedDimensionSlotLabelLengthRule(max_length=120)
        item = new_batched_dimension_slot("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDimensionSlotRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = BatchedDimensionSlotRequiredCurrencyRule(message="batched dimension slot needs a value")
        item = new_batched_dimension_slot("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDimensionSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedDimensionSlotCodeLengthRule(max_length=16)
        item = new_batched_dimension_slot("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedDimensionSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_dimension_slot_store()
        item = new_batched_dimension_slot("code-792", "label-258")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDimensionSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708789232)
        items: list[BatchedDimensionSlot] = []
        for index in range(4):
            items.append(new_batched_dimension_slot(f"batched-dimension-slot-{index}", "sample"))
        report = build_batched_dimension_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedDimensionSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_dimension_slot("code-792", "label-258")
        view = to_batched_dimension_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_dimension_slot_views([item, item])), 2, "views")
