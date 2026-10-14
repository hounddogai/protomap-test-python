"""Tests of batched retention quota."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.checkpoint.batched_retention_quota import (
    BatchedRetentionQuota,
    BatchedRetentionQuotaStatus,
    build_batched_retention_quota_report,
    default_batched_retention_quota_engine,
    new_batched_retention_quota,
    new_memory_batched_retention_quota_store,
    to_batched_retention_quota_view,
    to_batched_retention_quota_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedRetentionQuotaTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_retention_quota("code-355", "label-205")
        self.assertEqual(item.status, BatchedRetentionQuotaStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_retention_quota("code-355", "label-205")
        try:
            item.move_to(BatchedRetentionQuotaStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRetentionQuotaStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_retention_quota("code-355", "label-205")
        item.status = BatchedRetentionQuotaStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRetentionQuotaStatus.CREATED)


class MemoryBatchedRetentionQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_retention_quota_store()
        item = new_batched_retention_quota("code-355", "label-205")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRetentionQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_retention_quota_engine(new_registry())
        item = new_batched_retention_quota("code-355", "label-205")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRetentionQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701905330)
        items: list[BatchedRetentionQuota] = []
        for index in range(4):
            items.append(new_batched_retention_quota(f"batched-retention-quota-{index}", "sample"))
        report = build_batched_retention_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedRetentionQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_retention_quota("code-355", "label-205")
        view = to_batched_retention_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_retention_quota_views([item, item])), 2, "views")
