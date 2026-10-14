"""Tests of scheduled join path threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.threshold.scheduled_join_path_threshold import (
    ScheduledJoinPathThresholdStatus,
    new_memory_scheduled_join_path_threshold_store,
    new_scheduled_join_path_threshold,
    to_scheduled_join_path_threshold_view,
    to_scheduled_join_path_threshold_views,
)


class ScheduledJoinPathThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_join_path_threshold("code-112", "label-491")
        self.assertEqual(item.status, ScheduledJoinPathThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_scheduled_join_path_threshold("code-112", "label-491")
        try:
            item.move_to(ScheduledJoinPathThresholdStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledJoinPathThresholdStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_join_path_threshold("code-112", "label-491")
        item.status = ScheduledJoinPathThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledJoinPathThresholdStatus.IDLE)


class MemoryScheduledJoinPathThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_join_path_threshold_store()
        item = new_scheduled_join_path_threshold("code-112", "label-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledJoinPathThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_join_path_threshold("code-112", "label-491")
        view = to_scheduled_join_path_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_join_path_threshold_views([item, item])), 2, "views")
