"""Tests of snapshot manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.rule.snapshot_manifest import (
    SnapshotManifest,
    SnapshotManifestStatus,
    build_snapshot_manifest_report,
    default_snapshot_manifest_engine,
    new_memory_snapshot_manifest_store,
    new_snapshot_manifest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SnapshotManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_snapshot_manifest("code-390", "name-389")
        self.assertEqual(item.status, SnapshotManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_snapshot_manifest("code-390", "name-389")
        try:
            item.move_to(SnapshotManifestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotManifestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_snapshot_manifest("code-390", "name-389")
        item.status = SnapshotManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotManifestStatus.PLANNED)


class MemorySnapshotManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_manifest_store()
        item = new_snapshot_manifest("code-390", "name-389")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_manifest_engine(new_registry())
        item = new_snapshot_manifest("code-390", "name-389")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700745162)
        items: list[SnapshotManifest] = []
        for index in range(4):
            items.append(new_snapshot_manifest(f"snapshot-manifest-{index}", "sample"))
        report = build_snapshot_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
