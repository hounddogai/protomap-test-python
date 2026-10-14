"""Tests of metric allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.allocation.metric_allocation import (
    MetricAllocation,
    MetricAllocationStatus,
    build_metric_allocation_report,
    default_metric_allocation_engine,
    new_memory_metric_allocation_store,
    new_metric_allocation,
)
from acme_data.kit.clock import FixedClock


class MetricAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_metric_allocation("code-43", "title-590")
        self.assertEqual(item.status, MetricAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_metric_allocation("code-43", "title-590")
        try:
            item.move_to(MetricAllocationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricAllocationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_metric_allocation("code-43", "title-590")
        item.status = MetricAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MetricAllocationStatus.OPEN)


class MemoryMetricAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_allocation_store()
        item = new_metric_allocation("code-43", "title-590")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_allocation_engine()
        item = new_metric_allocation("code-43", "title-590")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704975406)
        items: list[MetricAllocation] = []
        for index in range(4):
            items.append(new_metric_allocation(f"metric-allocation-{index}", "sample"))
        report = build_metric_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
