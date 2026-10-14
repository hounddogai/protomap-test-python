"""Tests of batched replay segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.manifests.batched_replay_segment import (
    BatchedReplaySegmentStatus,
    default_batched_replay_segment_engine,
    new_batched_replay_segment,
    new_memory_batched_replay_segment_store,
    to_batched_replay_segment_view,
    to_batched_replay_segment_views,
)
from acme_data.kit.flags import new_registry


class BatchedReplaySegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_replay_segment("code-6", "title-778")
        self.assertEqual(item.status, BatchedReplaySegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_replay_segment("code-6", "title-778")
        try:
            item.move_to(BatchedReplaySegmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedReplaySegmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_replay_segment("code-6", "title-778")
        item.status = BatchedReplaySegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedReplaySegmentStatus.PROPOSED)


class MemoryBatchedReplaySegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_replay_segment_store()
        item = new_batched_replay_segment("code-6", "title-778")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedReplaySegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_replay_segment_engine(new_registry())
        item = new_batched_replay_segment("code-6", "title-778")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedReplaySegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_replay_segment("code-6", "title-778")
        view = to_batched_replay_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_replay_segment_views([item, item])), 2, "views")
