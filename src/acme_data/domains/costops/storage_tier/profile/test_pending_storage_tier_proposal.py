"""Tests of pending storage tier proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.profile.pending_storage_tier_proposal import (
    PendingStorageTierProposalStatus,
    default_pending_storage_tier_proposal_engine,
    new_memory_pending_storage_tier_proposal_store,
    new_pending_storage_tier_proposal,
    to_pending_storage_tier_proposal_view,
    to_pending_storage_tier_proposal_views,
)
from acme_data.kit.flags import new_registry


class PendingStorageTierProposalTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_storage_tier_proposal("code-568", "name-96")
        self.assertEqual(item.status, PendingStorageTierProposalStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_storage_tier_proposal("code-568", "name-96")
        try:
            item.move_to(PendingStorageTierProposalStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingStorageTierProposalStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_storage_tier_proposal("code-568", "name-96")
        item.status = PendingStorageTierProposalStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingStorageTierProposalStatus.CREATED)


class MemoryPendingStorageTierProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_storage_tier_proposal_store()
        item = new_pending_storage_tier_proposal("code-568", "name-96")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingStorageTierProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_storage_tier_proposal_engine(new_registry())
        item = new_pending_storage_tier_proposal("code-568", "name-96")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingStorageTierProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_storage_tier_proposal("code-568", "name-96")
        view = to_pending_storage_tier_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_storage_tier_proposal_views([item, item])), 2, "views")
