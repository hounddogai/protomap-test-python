"""Tests of adaptive replay manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_manifest.adaptive_replay_manifest import (
    AdaptiveReplayManifestStatus,
    new_adaptive_replay_manifest,
    to_adaptive_replay_manifest_view,
    to_adaptive_replay_manifest_views,
)


class AdaptiveReplayManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_replay_manifest("code-802", "name-201")
        self.assertEqual(item.status, AdaptiveReplayManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_replay_manifest("code-802", "name-201")
        try:
            item.move_to(AdaptiveReplayManifestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveReplayManifestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_replay_manifest("code-802", "name-201")
        item.status = AdaptiveReplayManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveReplayManifestStatus.DRAFT)


class AdaptiveReplayManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_replay_manifest("code-802", "name-201")
        view = to_adaptive_replay_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_replay_manifest_views([item, item])), 2, "views")
