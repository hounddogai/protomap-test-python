"""Tests of adaptive sync run review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.proposal.adaptive_sync_run_review import (
    AdaptiveSyncRunReviewStatus,
    new_adaptive_sync_run_review,
    new_memory_adaptive_sync_run_review_store,
    to_adaptive_sync_run_review_view,
    to_adaptive_sync_run_review_views,
)


class AdaptiveSyncRunReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_sync_run_review("code-782", "name-628")
        self.assertEqual(item.status, AdaptiveSyncRunReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_adaptive_sync_run_review("code-782", "name-628")
        try:
            item.move_to(AdaptiveSyncRunReviewStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveSyncRunReviewStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_sync_run_review("code-782", "name-628")
        item.status = AdaptiveSyncRunReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveSyncRunReviewStatus.REQUESTED)


class MemoryAdaptiveSyncRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_sync_run_review_store()
        item = new_adaptive_sync_run_review("code-782", "name-628")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveSyncRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_sync_run_review("code-782", "name-628")
        view = to_adaptive_sync_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_sync_run_review_views([item, item])), 2, "views")
