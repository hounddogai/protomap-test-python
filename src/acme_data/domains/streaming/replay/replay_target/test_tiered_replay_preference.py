"""Tests of tiered replay preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_target.tiered_replay_preference import (
    TieredReplayPreferenceStatus,
    new_memory_tiered_replay_preference_store,
    new_tiered_replay_preference,
)


class TieredReplayPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_replay_preference("code-867", "title-775")
        self.assertEqual(item.status, TieredReplayPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tiered_replay_preference("code-867", "title-775")
        try:
            item.move_to(TieredReplayPreferenceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredReplayPreferenceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_replay_preference("code-867", "title-775")
        item.status = TieredReplayPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredReplayPreferenceStatus.PLANNED)


class MemoryTieredReplayPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_replay_preference_store()
        item = new_tiered_replay_preference("code-867", "title-775")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
