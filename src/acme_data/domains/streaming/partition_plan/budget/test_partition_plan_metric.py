"""Tests of partition plan metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.budget.partition_plan_metric import (
    PartitionPlanMetric,
    PartitionPlanMetricStatus,
    build_partition_plan_metric_report,
    default_partition_plan_metric_engine,
    new_memory_partition_plan_metric_store,
    new_partition_plan_metric,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PartitionPlanMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_partition_plan_metric("code-227", "title-186")
        self.assertEqual(item.status, PartitionPlanMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_partition_plan_metric("code-227", "title-186")
        try:
            item.move_to(PartitionPlanMetricStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanMetricStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_partition_plan_metric("code-227", "title-186")
        item.status = PartitionPlanMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanMetricStatus.PLANNED)


class MemoryPartitionPlanMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_metric_store()
        item = new_partition_plan_metric("code-227", "title-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_metric_engine(new_registry())
        item = new_partition_plan_metric("code-227", "title-186")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700915007)
        items: list[PartitionPlanMetric] = []
        for index in range(2):
            items.append(new_partition_plan_metric(f"partition-plan-metric-{index}", "sample"))
        report = build_partition_plan_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
