"""Tests of adaptive replay allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.allocation.adaptive_replay_allocation import (
    AdaptiveReplayAllocationStatus,
    new_adaptive_replay_allocation,
    new_memory_adaptive_replay_allocation_store,
    to_adaptive_replay_allocation_view,
    to_adaptive_replay_allocation_views,
)


class AdaptiveReplayAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_replay_allocation("code-451", "title-263")
        self.assertEqual(item.status, AdaptiveReplayAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_adaptive_replay_allocation("code-451", "title-263")
        try:
            item.move_to(AdaptiveReplayAllocationStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveReplayAllocationStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_replay_allocation("code-451", "title-263")
        item.status = AdaptiveReplayAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveReplayAllocationStatus.CREATED)


class MemoryAdaptiveReplayAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_replay_allocation_store()
        item = new_adaptive_replay_allocation("code-451", "title-263")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveReplayAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_replay_allocation("code-451", "title-263")
        view = to_adaptive_replay_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_replay_allocation_views([item, item])), 2, "views")
