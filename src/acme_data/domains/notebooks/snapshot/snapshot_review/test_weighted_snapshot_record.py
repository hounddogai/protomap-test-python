"""Tests of weighted snapshot record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_review.weighted_snapshot_record import (
    WeightedSnapshotRecordStatus,
    default_weighted_snapshot_record_engine,
    new_weighted_snapshot_record,
    to_weighted_snapshot_record_view,
    to_weighted_snapshot_record_views,
)
from acme_data.kit.flags import new_registry


class WeightedSnapshotRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_snapshot_record("code-597", "name-140")
        self.assertEqual(item.status, WeightedSnapshotRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_snapshot_record("code-597", "name-140")
        try:
            item.move_to(WeightedSnapshotRecordStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedSnapshotRecordStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_snapshot_record("code-597", "name-140")
        item.status = WeightedSnapshotRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedSnapshotRecordStatus.REQUESTED)


class WeightedSnapshotRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_snapshot_record_engine(new_registry())
        item = new_weighted_snapshot_record("code-597", "name-140")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedSnapshotRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_snapshot_record("code-597", "name-140")
        view = to_weighted_snapshot_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_snapshot_record_views([item, item])), 2, "views")
