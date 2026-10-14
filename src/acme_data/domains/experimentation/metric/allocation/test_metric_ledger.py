"""Tests of metric ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.allocation.metric_ledger import (
    MetricLedgerStatus,
    new_memory_metric_ledger_store,
    new_metric_ledger,
    to_metric_ledger_view,
    to_metric_ledger_views,
)


class MetricLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_metric_ledger("code-126", "title-320")
        self.assertEqual(item.status, MetricLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_metric_ledger("code-126", "title-320")
        try:
            item.move_to(MetricLedgerStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricLedgerStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_metric_ledger("code-126", "title-320")
        item.status = MetricLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MetricLedgerStatus.NEW)


class MemoryMetricLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_ledger_store()
        item = new_metric_ledger("code-126", "title-320")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_ledger("code-126", "title-320")
        view = to_metric_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_ledger_views([item, item])), 2, "views")
