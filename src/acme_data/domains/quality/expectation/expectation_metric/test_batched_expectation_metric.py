"""Tests of batched expectation metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_metric.batched_expectation_metric import (
    BatchedExpectationMetric,
    BatchedExpectationMetricStatus,
    build_batched_expectation_metric_report,
    new_batched_expectation_metric,
    new_memory_batched_expectation_metric_store,
)
from acme_data.kit.clock import FixedClock


class BatchedExpectationMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_expectation_metric("code-91", "title-885")
        self.assertEqual(item.status, BatchedExpectationMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_expectation_metric("code-91", "title-885")
        try:
            item.move_to(BatchedExpectationMetricStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExpectationMetricStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_expectation_metric("code-91", "title-885")
        item.status = BatchedExpectationMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedExpectationMetricStatus.PROPOSED)


class MemoryBatchedExpectationMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_expectation_metric_store()
        item = new_batched_expectation_metric("code-91", "title-885")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExpectationMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709263162)
        items: list[BatchedExpectationMetric] = []
        for index in range(4):
            items.append(new_batched_expectation_metric(f"batched-expectation-metric-{index}", "sample"))
        report = build_batched_expectation_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
