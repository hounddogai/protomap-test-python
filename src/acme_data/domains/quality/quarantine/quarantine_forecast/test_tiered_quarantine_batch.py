"""Tests of tiered quarantine batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_forecast.tiered_quarantine_batch import (
    TieredQuarantineBatchStatus,
    new_memory_tiered_quarantine_batch_store,
    new_tiered_quarantine_batch,
    to_tiered_quarantine_batch_view,
    to_tiered_quarantine_batch_views,
)


class TieredQuarantineBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_quarantine_batch("code-702", "name-279")
        self.assertEqual(item.status, TieredQuarantineBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tiered_quarantine_batch("code-702", "name-279")
        try:
            item.move_to(TieredQuarantineBatchStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQuarantineBatchStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_quarantine_batch("code-702", "name-279")
        item.status = TieredQuarantineBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredQuarantineBatchStatus.PLANNED)


class MemoryTieredQuarantineBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_quarantine_batch_store()
        item = new_tiered_quarantine_batch("code-702", "name-279")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredQuarantineBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_quarantine_batch("code-702", "name-279")
        view = to_tiered_quarantine_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_quarantine_batch_views([item, item])), 2, "views")
