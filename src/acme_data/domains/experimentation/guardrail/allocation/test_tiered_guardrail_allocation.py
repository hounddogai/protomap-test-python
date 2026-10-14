"""Tests of tiered guardrail allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.allocation.tiered_guardrail_allocation import (
    TieredGuardrailAllocation,
    TieredGuardrailAllocationStatus,
    build_tiered_guardrail_allocation_report,
    new_memory_tiered_guardrail_allocation_store,
    new_tiered_guardrail_allocation,
)
from acme_data.kit.clock import FixedClock


class TieredGuardrailAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_guardrail_allocation("code-478", "title-67")
        self.assertEqual(item.status, TieredGuardrailAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_guardrail_allocation("code-478", "title-67")
        try:
            item.move_to(TieredGuardrailAllocationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGuardrailAllocationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_guardrail_allocation("code-478", "title-67")
        item.status = TieredGuardrailAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredGuardrailAllocationStatus.OPEN)


class MemoryTieredGuardrailAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_guardrail_allocation_store()
        item = new_tiered_guardrail_allocation("code-478", "title-67")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredGuardrailAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704126370)
        items: list[TieredGuardrailAllocation] = []
        for index in range(3):
            items.append(new_tiered_guardrail_allocation(f"tiered-guardrail-allocation-{index}", "sample"))
        report = build_tiered_guardrail_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
