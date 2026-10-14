"""Tests of fallback replay proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_proposal.fallback_replay_proposal import (
    FallbackReplayProposalStatus,
    default_fallback_replay_proposal_engine,
    new_fallback_replay_proposal,
    new_memory_fallback_replay_proposal_store,
    to_fallback_replay_proposal_view,
    to_fallback_replay_proposal_views,
)
from acme_data.kit.flags import new_registry


class FallbackReplayProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_replay_proposal("code-698", "label-84")
        self.assertEqual(item.status, FallbackReplayProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_replay_proposal("code-698", "label-84")
        try:
            item.move_to(FallbackReplayProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackReplayProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_replay_proposal("code-698", "label-84")
        item.status = FallbackReplayProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackReplayProposalStatus.REQUESTED)


class MemoryFallbackReplayProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_replay_proposal_store()
        item = new_fallback_replay_proposal("code-698", "label-84")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackReplayProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_replay_proposal_engine(new_registry())
        item = new_fallback_replay_proposal("code-698", "label-84")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackReplayProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_replay_proposal("code-698", "label-84")
        view = to_fallback_replay_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_replay_proposal_views([item, item])), 2, "views")
