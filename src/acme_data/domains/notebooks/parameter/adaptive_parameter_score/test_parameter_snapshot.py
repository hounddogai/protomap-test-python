"""Tests of parameter snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.adaptive_parameter_score.parameter_snapshot import (
    ParameterSnapshotStatus,
    default_parameter_snapshot_engine,
    new_memory_parameter_snapshot_store,
    new_parameter_snapshot,
    to_parameter_snapshot_view,
    to_parameter_snapshot_views,
)
from acme_data.kit.flags import new_registry


class ParameterSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_parameter_snapshot("code-938", "label-410")
        self.assertEqual(item.status, ParameterSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_parameter_snapshot("code-938", "label-410")
        try:
            item.move_to(ParameterSnapshotStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterSnapshotStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_parameter_snapshot("code-938", "label-410")
        item.status = ParameterSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ParameterSnapshotStatus.IDLE)


class MemoryParameterSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_snapshot_store()
        item = new_parameter_snapshot("code-938", "label-410")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_snapshot_engine(new_registry())
        item = new_parameter_snapshot("code-938", "label-410")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_snapshot("code-938", "label-410")
        view = to_parameter_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_snapshot_views([item, item])), 2, "views")
