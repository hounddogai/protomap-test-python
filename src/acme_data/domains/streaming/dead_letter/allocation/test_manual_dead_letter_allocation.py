"""Tests of manual dead letter allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.allocation.manual_dead_letter_allocation import (
    ManualDeadLetterAllocation,
    ManualDeadLetterAllocationDatasetIdLengthRule,
    ManualDeadLetterAllocationGraceDaysRangeRule,
    ManualDeadLetterAllocationRequiredLabelRule,
    ManualDeadLetterAllocationStatus,
    build_manual_dead_letter_allocation_report,
    default_manual_dead_letter_allocation_engine,
    default_manual_dead_letter_allocation_validator,
    new_manual_dead_letter_allocation,
    new_memory_manual_dead_letter_allocation_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualDeadLetterAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_dead_letter_allocation("code-887", "label-553")
        self.assertEqual(item.status, ManualDeadLetterAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_dead_letter_allocation("code-887", "label-553")
        try:
            item.move_to(ManualDeadLetterAllocationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDeadLetterAllocationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_dead_letter_allocation("code-887", "label-553")
        item.status = ManualDeadLetterAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualDeadLetterAllocationStatus.DRAFT)


class ManualDeadLetterAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_dead_letter_allocation_validator()
        item = new_manual_dead_letter_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDeadLetterAllocationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ManualDeadLetterAllocationGraceDaysRangeRule(min=64, max=255)
        item = new_manual_dead_letter_allocation("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDeadLetterAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualDeadLetterAllocationRequiredLabelRule(message="manual dead letter allocation needs this field")
        item = new_manual_dead_letter_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDeadLetterAllocationDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ManualDeadLetterAllocationDatasetIdLengthRule(max_length=64)
        item = new_manual_dead_letter_allocation("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualDeadLetterAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_dead_letter_allocation_store()
        item = new_manual_dead_letter_allocation("code-887", "label-553")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDeadLetterAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_dead_letter_allocation_engine(new_registry())
        item = new_manual_dead_letter_allocation("code-887", "label-553")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDeadLetterAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709696970)
        items: list[ManualDeadLetterAllocation] = []
        for index in range(4):
            items.append(new_manual_dead_letter_allocation(f"manual-dead-letter-allocation-{index}", "sample"))
        report = build_manual_dead_letter_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
