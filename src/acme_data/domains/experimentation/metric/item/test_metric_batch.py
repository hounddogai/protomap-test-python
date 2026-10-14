"""Tests of metric batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.item.metric_batch import (
    MetricBatchStatus,
    new_memory_metric_batch_store,
    new_metric_batch,
    to_metric_batch_view,
    to_metric_batch_views,
)


class MetricBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_metric_batch("code-101", "label-148")
        self.assertEqual(item.status, MetricBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_metric_batch("code-101", "label-148")
        try:
            item.move_to(MetricBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_metric_batch("code-101", "label-148")
        item.status = MetricBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MetricBatchStatus.DRAFT)


class MemoryMetricBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_batch_store()
        item = new_metric_batch("code-101", "label-148")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_batch("code-101", "label-148")
        view = to_metric_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_batch_views([item, item])), 2, "views")
