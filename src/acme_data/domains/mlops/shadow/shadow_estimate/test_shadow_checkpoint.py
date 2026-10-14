"""Tests of shadow checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_estimate.shadow_checkpoint import (
    ShadowCheckpointStatus,
    new_memory_shadow_checkpoint_store,
    new_shadow_checkpoint,
    to_shadow_checkpoint_view,
    to_shadow_checkpoint_views,
)


class ShadowCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_shadow_checkpoint("code-889", "title-476")
        self.assertEqual(item.status, ShadowCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_shadow_checkpoint("code-889", "title-476")
        try:
            item.move_to(ShadowCheckpointStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowCheckpointStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_shadow_checkpoint("code-889", "title-476")
        item.status = ShadowCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ShadowCheckpointStatus.IDLE)


class MemoryShadowCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_checkpoint_store()
        item = new_shadow_checkpoint("code-889", "title-476")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_checkpoint("code-889", "title-476")
        view = to_shadow_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_checkpoint_views([item, item])), 2, "views")
