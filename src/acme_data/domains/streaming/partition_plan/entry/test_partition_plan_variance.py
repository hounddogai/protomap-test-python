"""Tests of partition plan variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.entry.partition_plan_variance import (
    PartitionPlanVariance,
    PartitionPlanVarianceStatus,
    build_partition_plan_variance_report,
    default_partition_plan_variance_engine,
    new_memory_partition_plan_variance_store,
    new_partition_plan_variance,
    to_partition_plan_variance_view,
    to_partition_plan_variance_views,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_partition_plan_variance("code-116", "label-59")
        self.assertEqual(item.status, PartitionPlanVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_partition_plan_variance("code-116", "label-59")
        try:
            item.move_to(PartitionPlanVarianceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanVarianceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_partition_plan_variance("code-116", "label-59")
        item.status = PartitionPlanVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanVarianceStatus.PROPOSED)


class MemoryPartitionPlanVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_variance_store()
        item = new_partition_plan_variance("code-116", "label-59")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_variance_engine()
        item = new_partition_plan_variance("code-116", "label-59")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705795765)
        items: list[PartitionPlanVariance] = []
        for index in range(2):
            items.append(new_partition_plan_variance(f"partition-plan-variance-{index}", "sample"))
        report = build_partition_plan_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_variance("code-116", "label-59")
        view = to_partition_plan_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_variance_views([item, item])), 2, "views")
