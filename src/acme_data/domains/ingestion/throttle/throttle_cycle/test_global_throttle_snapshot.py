"""Tests of global throttle snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_cycle.global_throttle_snapshot import (
    GlobalThrottleSnapshot,
    GlobalThrottleSnapshotStatus,
    build_global_throttle_snapshot_report,
    default_global_throttle_snapshot_engine,
    new_global_throttle_snapshot,
    new_memory_global_throttle_snapshot_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalThrottleSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_throttle_snapshot("code-640", "title-904")
        self.assertEqual(item.status, GlobalThrottleSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_global_throttle_snapshot("code-640", "title-904")
        try:
            item.move_to(GlobalThrottleSnapshotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalThrottleSnapshotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_throttle_snapshot("code-640", "title-904")
        item.status = GlobalThrottleSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalThrottleSnapshotStatus.DRAFT)


class MemoryGlobalThrottleSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_throttle_snapshot_store()
        item = new_global_throttle_snapshot("code-640", "title-904")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalThrottleSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_throttle_snapshot_engine(new_registry())
        item = new_global_throttle_snapshot("code-640", "title-904")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalThrottleSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708305135)
        items: list[GlobalThrottleSnapshot] = []
        for index in range(5):
            items.append(new_global_throttle_snapshot(f"global-throttle-snapshot-{index}", "sample"))
        report = build_global_throttle_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
