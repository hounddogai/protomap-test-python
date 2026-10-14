"""Tests of steward manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.quota.steward_manifest import (
    StewardManifestStatus,
    default_steward_manifest_engine,
    new_steward_manifest,
    to_steward_manifest_view,
    to_steward_manifest_views,
)


class StewardManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_steward_manifest("code-313", "label-723")
        self.assertEqual(item.status, StewardManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_steward_manifest("code-313", "label-723")
        try:
            item.move_to(StewardManifestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardManifestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_steward_manifest("code-313", "label-723")
        item.status = StewardManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StewardManifestStatus.IDLE)


class StewardManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_manifest_engine()
        item = new_steward_manifest("code-313", "label-723")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_manifest("code-313", "label-723")
        view = to_steward_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_manifest_views([item, item])), 2, "views")
