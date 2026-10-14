"""Tests of manual replay estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.estimate.manual_replay_estimate import (
    ManualReplayEstimateStatus,
    new_manual_replay_estimate,
    new_memory_manual_replay_estimate_store,
    to_manual_replay_estimate_view,
    to_manual_replay_estimate_views,
)


class ManualReplayEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_replay_estimate("code-544", "label-703")
        self.assertEqual(item.status, ManualReplayEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_replay_estimate("code-544", "label-703")
        try:
            item.move_to(ManualReplayEstimateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualReplayEstimateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_replay_estimate("code-544", "label-703")
        item.status = ManualReplayEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualReplayEstimateStatus.NEW)


class MemoryManualReplayEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_replay_estimate_store()
        item = new_manual_replay_estimate("code-544", "label-703")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualReplayEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_replay_estimate("code-544", "label-703")
        view = to_manual_replay_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_replay_estimate_views([item, item])), 2, "views")
