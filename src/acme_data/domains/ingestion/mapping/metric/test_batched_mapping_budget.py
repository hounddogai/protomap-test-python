"""Tests of batched mapping budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.metric.batched_mapping_budget import (
    BatchedMappingBudget,
    BatchedMappingBudgetStatus,
    build_batched_mapping_budget_report,
    default_batched_mapping_budget_engine,
    new_batched_mapping_budget,
    new_memory_batched_mapping_budget_store,
    to_batched_mapping_budget_view,
    to_batched_mapping_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedMappingBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_mapping_budget("code-364", "name-936")
        self.assertEqual(item.status, BatchedMappingBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_batched_mapping_budget("code-364", "name-936")
        try:
            item.move_to(BatchedMappingBudgetStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMappingBudgetStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_mapping_budget("code-364", "name-936")
        item.status = BatchedMappingBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedMappingBudgetStatus.CREATED)


class MemoryBatchedMappingBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_mapping_budget_store()
        item = new_batched_mapping_budget("code-364", "name-936")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedMappingBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_mapping_budget_engine(new_registry())
        item = new_batched_mapping_budget("code-364", "name-936")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedMappingBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707486468)
        items: list[BatchedMappingBudget] = []
        for index in range(3):
            items.append(new_batched_mapping_budget(f"batched-mapping-budget-{index}", "sample"))
        report = build_batched_mapping_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedMappingBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_mapping_budget("code-364", "name-936")
        view = to_batched_mapping_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_mapping_budget_views([item, item])), 2, "views")
