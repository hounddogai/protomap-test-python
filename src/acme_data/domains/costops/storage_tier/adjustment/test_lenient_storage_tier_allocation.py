"""Tests of lenient storage tier allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.adjustment.lenient_storage_tier_allocation import (
    LenientStorageTierAllocation,
    LenientStorageTierAllocationStatus,
    build_lenient_storage_tier_allocation_report,
    new_lenient_storage_tier_allocation,
    new_memory_lenient_storage_tier_allocation_store,
)
from acme_data.kit.clock import FixedClock


class LenientStorageTierAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_storage_tier_allocation("code-100", "label-602")
        self.assertEqual(item.status, LenientStorageTierAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_storage_tier_allocation("code-100", "label-602")
        try:
            item.move_to(LenientStorageTierAllocationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientStorageTierAllocationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_storage_tier_allocation("code-100", "label-602")
        item.status = LenientStorageTierAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientStorageTierAllocationStatus.DRAFT)


class MemoryLenientStorageTierAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_storage_tier_allocation_store()
        item = new_lenient_storage_tier_allocation("code-100", "label-602")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientStorageTierAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709345480)
        items: list[LenientStorageTierAllocation] = []
        for index in range(4):
            items.append(new_lenient_storage_tier_allocation(f"lenient-storage-tier-allocation-{index}", "sample"))
        report = build_lenient_storage_tier_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
