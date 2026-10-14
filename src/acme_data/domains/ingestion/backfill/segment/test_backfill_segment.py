"""Tests of backfill segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.segment.backfill_segment import (
    BackfillSegmentStatus,
    new_backfill_segment,
    new_memory_backfill_segment_store,
)


class BackfillSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_backfill_segment("code-337", "name-793")
        self.assertEqual(item.status, BackfillSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_backfill_segment("code-337", "name-793")
        try:
            item.move_to(BackfillSegmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillSegmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_backfill_segment("code-337", "name-793")
        item.status = BackfillSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BackfillSegmentStatus.OPEN)


class MemoryBackfillSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_segment_store()
        item = new_backfill_segment("code-337", "name-793")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
