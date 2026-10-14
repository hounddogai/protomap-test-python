"""Tests of primary replay mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.mapping.primary_replay_mapping import (
    PrimaryReplayMappingStatus,
    default_primary_replay_mapping_engine,
    new_memory_primary_replay_mapping_store,
    new_primary_replay_mapping,
    to_primary_replay_mapping_view,
    to_primary_replay_mapping_views,
)
from acme_data.kit.flags import new_registry


class PrimaryReplayMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_replay_mapping("code-388", "title-492")
        self.assertEqual(item.status, PrimaryReplayMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_replay_mapping("code-388", "title-492")
        try:
            item.move_to(PrimaryReplayMappingStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryReplayMappingStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_replay_mapping("code-388", "title-492")
        item.status = PrimaryReplayMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryReplayMappingStatus.OPEN)


class MemoryPrimaryReplayMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_replay_mapping_store()
        item = new_primary_replay_mapping("code-388", "title-492")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryReplayMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_replay_mapping_engine(new_registry())
        item = new_primary_replay_mapping("code-388", "title-492")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryReplayMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_replay_mapping("code-388", "title-492")
        view = to_primary_replay_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_replay_mapping_views([item, item])), 2, "views")
