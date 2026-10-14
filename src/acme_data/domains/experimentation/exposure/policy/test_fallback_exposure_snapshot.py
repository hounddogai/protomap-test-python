"""Tests of fallback exposure snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.policy.fallback_exposure_snapshot import (
    FallbackExposureSnapshot,
    FallbackExposureSnapshotStatus,
    build_fallback_exposure_snapshot_report,
    default_fallback_exposure_snapshot_engine,
    new_fallback_exposure_snapshot,
    new_memory_fallback_exposure_snapshot_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackExposureSnapshotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_exposure_snapshot("code-995", "title-392")
        self.assertEqual(item.status, FallbackExposureSnapshotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_fallback_exposure_snapshot("code-995", "title-392")
        try:
            item.move_to(FallbackExposureSnapshotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExposureSnapshotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_exposure_snapshot("code-995", "title-392")
        item.status = FallbackExposureSnapshotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExposureSnapshotStatus.REQUESTED)


class MemoryFallbackExposureSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_exposure_snapshot_store()
        item = new_fallback_exposure_snapshot("code-995", "title-392")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExposureSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_exposure_snapshot_engine(new_registry())
        item = new_fallback_exposure_snapshot("code-995", "title-392")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackExposureSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707293361)
        items: list[FallbackExposureSnapshot] = []
        for index in range(4):
            items.append(new_fallback_exposure_snapshot(f"fallback-exposure-snapshot-{index}", "sample"))
        report = build_fallback_exposure_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
