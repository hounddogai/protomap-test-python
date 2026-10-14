"""Tests of backfill request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.budget.backfill_request import (
    BackfillRequestStatus,
    new_backfill_request,
    new_memory_backfill_request_store,
)


class BackfillRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_backfill_request("code-571", "label-438")
        self.assertEqual(item.status, BackfillRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_backfill_request("code-571", "label-438")
        try:
            item.move_to(BackfillRequestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillRequestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_backfill_request("code-571", "label-438")
        item.status = BackfillRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BackfillRequestStatus.PLANNED)


class MemoryBackfillRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_request_store()
        item = new_backfill_request("code-571", "label-438")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
