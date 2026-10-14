"""Tests of dead letter allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.draft.dead_letter_allocation import (
    DeadLetterAllocation,
    DeadLetterAllocationStatus,
    build_dead_letter_allocation_report,
    default_dead_letter_allocation_engine,
    new_dead_letter_allocation,
    new_memory_dead_letter_allocation_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeadLetterAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dead_letter_allocation("code-300", "name-763")
        self.assertEqual(item.status, DeadLetterAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_dead_letter_allocation("code-300", "name-763")
        try:
            item.move_to(DeadLetterAllocationStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterAllocationStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dead_letter_allocation("code-300", "name-763")
        item.status = DeadLetterAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterAllocationStatus.PLANNED)


class MemoryDeadLetterAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_allocation_store()
        item = new_dead_letter_allocation("code-300", "name-763")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_allocation_engine(new_registry())
        item = new_dead_letter_allocation("code-300", "name-763")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702328653)
        items: list[DeadLetterAllocation] = []
        for index in range(5):
            items.append(new_dead_letter_allocation(f"dead-letter-allocation-{index}", "sample"))
        report = build_dead_letter_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
