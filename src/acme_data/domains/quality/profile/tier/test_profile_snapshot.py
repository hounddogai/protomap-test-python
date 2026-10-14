"""Tests of profile snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.tier.profile_snapshot import (
    ProfileSnapshotStatus,
    default_profile_snapshot_engine,
    new_profile_snapshot,
    to_profile_snapshot_view,
    to_profile_snapshot_views,
)
from acme_data.kit.flags import new_registry


class ProfileSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_profile_snapshot("code-434", "title-475")
        self.assertEqual(item.status, ProfileSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_profile_snapshot("code-434", "title-475")
        try:
            item.move_to(ProfileSnapshotStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileSnapshotStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_profile_snapshot("code-434", "title-475")
        item.status = ProfileSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ProfileSnapshotStatus.NEW)


class ProfileSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_snapshot_engine(new_registry())
        item = new_profile_snapshot("code-434", "title-475")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_snapshot("code-434", "title-475")
        view = to_profile_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_snapshot_views([item, item])), 2, "views")
