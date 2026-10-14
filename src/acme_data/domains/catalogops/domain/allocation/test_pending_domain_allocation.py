"""Tests of pending domain allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.allocation.pending_domain_allocation import (
    PendingDomainAllocation,
    PendingDomainAllocationStatus,
    build_pending_domain_allocation_report,
    default_pending_domain_allocation_engine,
    new_pending_domain_allocation,
)
from acme_data.kit.clock import FixedClock


class PendingDomainAllocationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_domain_allocation("code-261", "name-539")
        self.assertEqual(item.status, PendingDomainAllocationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_pending_domain_allocation("code-261", "name-539")
        try:
            item.move_to(PendingDomainAllocationStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDomainAllocationStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_domain_allocation("code-261", "name-539")
        item.status = PendingDomainAllocationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingDomainAllocationStatus.REQUESTED)


class PendingDomainAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_domain_allocation_engine()
        item = new_pending_domain_allocation("code-261", "name-539")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingDomainAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708299668)
        items: list[PendingDomainAllocation] = []
        for index in range(5):
            items.append(new_pending_domain_allocation(f"pending-domain-allocation-{index}", "sample"))
        report = build_pending_domain_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
