"""Tests of batched mapping summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_quota.batched_mapping_summary import (
    BatchedMappingSummaryStatus,
    default_batched_mapping_summary_engine,
    new_batched_mapping_summary,
    new_memory_batched_mapping_summary_store,
)


class BatchedMappingSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_mapping_summary("code-313", "label-958")
        self.assertEqual(item.status, BatchedMappingSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_batched_mapping_summary("code-313", "label-958")
        try:
            item.move_to(BatchedMappingSummaryStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMappingSummaryStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_mapping_summary("code-313", "label-958")
        item.status = BatchedMappingSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedMappingSummaryStatus.DRAFT)


class MemoryBatchedMappingSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_mapping_summary_store()
        item = new_batched_mapping_summary("code-313", "label-958")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedMappingSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_mapping_summary_engine()
        item = new_batched_mapping_summary("code-313", "label-958")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
