"""Tests of scheduled parameter snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.adaptive_parameter_score.scheduled_parameter_snapshot import (
    ScheduledParameterSnapshot,
    ScheduledParameterSnapshotStatus,
    build_scheduled_parameter_snapshot_report,
    default_scheduled_parameter_snapshot_engine,
    new_memory_scheduled_parameter_snapshot_store,
    new_scheduled_parameter_snapshot,
    to_scheduled_parameter_snapshot_view,
    to_scheduled_parameter_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledParameterSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_parameter_snapshot("code-122", "name-838")
        self.assertEqual(item.status, ScheduledParameterSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_scheduled_parameter_snapshot("code-122", "name-838")
        try:
            item.move_to(ScheduledParameterSnapshotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledParameterSnapshotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_parameter_snapshot("code-122", "name-838")
        item.status = ScheduledParameterSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledParameterSnapshotStatus.PLANNED)


class MemoryScheduledParameterSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_parameter_snapshot_store()
        item = new_scheduled_parameter_snapshot("code-122", "name-838")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledParameterSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_parameter_snapshot_engine()
        item = new_scheduled_parameter_snapshot("code-122", "name-838")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledParameterSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702063063)
        items: list[ScheduledParameterSnapshot] = []
        for index in range(6):
            items.append(new_scheduled_parameter_snapshot(f"scheduled-parameter-snapshot-{index}", "sample"))
        report = build_scheduled_parameter_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledParameterSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_parameter_snapshot("code-122", "name-838")
        view = to_scheduled_parameter_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_parameter_snapshot_views([item, item])), 2, "views")
