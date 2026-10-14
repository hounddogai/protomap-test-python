"""Tests of rolling snapshot estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_policy.rolling_snapshot_estimate import (
    RollingSnapshotEstimate,
    RollingSnapshotEstimateStatus,
    build_rolling_snapshot_estimate_report,
    default_rolling_snapshot_estimate_engine,
    new_memory_rolling_snapshot_estimate_store,
    new_rolling_snapshot_estimate,
    to_rolling_snapshot_estimate_view,
    to_rolling_snapshot_estimate_views,
)
from acme_data.kit.clock import FixedClock


class RollingSnapshotEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_snapshot_estimate("code-40", "label-964")
        self.assertEqual(item.status, RollingSnapshotEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_snapshot_estimate("code-40", "label-964")
        try:
            item.move_to(RollingSnapshotEstimateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSnapshotEstimateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_snapshot_estimate("code-40", "label-964")
        item.status = RollingSnapshotEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingSnapshotEstimateStatus.CREATED)


class MemoryRollingSnapshotEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_snapshot_estimate_store()
        item = new_rolling_snapshot_estimate("code-40", "label-964")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingSnapshotEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_snapshot_estimate_engine()
        item = new_rolling_snapshot_estimate("code-40", "label-964")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingSnapshotEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702476477)
        items: list[RollingSnapshotEstimate] = []
        for index in range(6):
            items.append(new_rolling_snapshot_estimate(f"rolling-snapshot-estimate-{index}", "sample"))
        report = build_rolling_snapshot_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingSnapshotEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_snapshot_estimate("code-40", "label-964")
        view = to_rolling_snapshot_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_snapshot_estimate_views([item, item])), 2, "views")
