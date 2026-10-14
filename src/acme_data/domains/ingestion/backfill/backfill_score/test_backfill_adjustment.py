"""Tests of backfill adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_score.backfill_adjustment import (
    BackfillAdjustmentStatus,
    new_backfill_adjustment,
    new_memory_backfill_adjustment_store,
)


class BackfillAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_backfill_adjustment("code-523", "title-788")
        self.assertEqual(item.status, BackfillAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_backfill_adjustment("code-523", "title-788")
        try:
            item.move_to(BackfillAdjustmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillAdjustmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_backfill_adjustment("code-523", "title-788")
        item.status = BackfillAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BackfillAdjustmentStatus.NEW)


class MemoryBackfillAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_adjustment_store()
        item = new_backfill_adjustment("code-523", "title-788")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
