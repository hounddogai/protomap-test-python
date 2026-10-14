"""Tests of replay adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.rollup.replay_adjustment import (
    ReplayAdjustmentStatus,
    new_memory_replay_adjustment_store,
    new_replay_adjustment,
    to_replay_adjustment_view,
    to_replay_adjustment_views,
)


class ReplayAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_replay_adjustment("code-486", "name-927")
        self.assertEqual(item.status, ReplayAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_replay_adjustment("code-486", "name-927")
        try:
            item.move_to(ReplayAdjustmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayAdjustmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_replay_adjustment("code-486", "name-927")
        item.status = ReplayAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ReplayAdjustmentStatus.OPEN)


class MemoryReplayAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_adjustment_store()
        item = new_replay_adjustment("code-486", "name-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_adjustment("code-486", "name-927")
        view = to_replay_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_adjustment_views([item, item])), 2, "views")
