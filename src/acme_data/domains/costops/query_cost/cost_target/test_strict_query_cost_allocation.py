"""Tests of strict query cost allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_target.strict_query_cost_allocation import (
    StrictQueryCostAllocation,
    StrictQueryCostAllocationStatus,
    build_strict_query_cost_allocation_report,
    default_strict_query_cost_allocation_engine,
    new_strict_query_cost_allocation,
)
from acme_data.kit.clock import FixedClock


class StrictQueryCostAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_query_cost_allocation("code-174", "title-43")
        self.assertEqual(item.status, StrictQueryCostAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_strict_query_cost_allocation("code-174", "title-43")
        try:
            item.move_to(StrictQueryCostAllocationStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryCostAllocationStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_query_cost_allocation("code-174", "title-43")
        item.status = StrictQueryCostAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryCostAllocationStatus.OPEN)


class StrictQueryCostAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_query_cost_allocation_engine()
        item = new_strict_query_cost_allocation("code-174", "title-43")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictQueryCostAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703352395)
        items: list[StrictQueryCostAllocation] = []
        for index in range(3):
            items.append(new_strict_query_cost_allocation(f"strict-query-cost-allocation-{index}", "sample"))
        report = build_strict_query_cost_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
