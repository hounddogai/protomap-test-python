"""Tests of replay claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.review.replay_claim import (
    ReplayClaimStatus,
    new_memory_replay_claim_store,
    new_replay_claim,
)


class ReplayClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_replay_claim("code-800", "title-366")
        self.assertEqual(item.status, ReplayClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_replay_claim("code-800", "title-366")
        try:
            item.move_to(ReplayClaimStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayClaimStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_replay_claim("code-800", "title-366")
        item.status = ReplayClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ReplayClaimStatus.PLANNED)


class MemoryReplayClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_claim_store()
        item = new_replay_claim("code-800", "title-366")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
