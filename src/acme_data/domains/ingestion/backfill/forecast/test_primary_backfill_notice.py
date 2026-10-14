"""Tests of primary backfill notice."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.forecast.primary_backfill_notice import (
    PrimaryBackfillNoticeStatus,
    new_memory_primary_backfill_notice_store,
    new_primary_backfill_notice,
)


class PrimaryBackfillNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_backfill_notice("code-692", "label-923")
        self.assertEqual(item.status, PrimaryBackfillNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_backfill_notice("code-692", "label-923")
        try:
            item.move_to(PrimaryBackfillNoticeStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryBackfillNoticeStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_backfill_notice("code-692", "label-923")
        item.status = PrimaryBackfillNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryBackfillNoticeStatus.CREATED)


class MemoryPrimaryBackfillNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_backfill_notice_store()
        item = new_primary_backfill_notice("code-692", "label-923")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
