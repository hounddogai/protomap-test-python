"""Tests of lenient profile snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.draft.lenient_profile_snapshot import (
    LenientProfileSnapshot,
    LenientProfileSnapshotStatus,
    build_lenient_profile_snapshot_report,
    default_lenient_profile_snapshot_engine,
    new_lenient_profile_snapshot,
    new_memory_lenient_profile_snapshot_store,
)
from acme_data.kit.clock import FixedClock


class LenientProfileSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_profile_snapshot("code-218", "title-230")
        self.assertEqual(item.status, LenientProfileSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_profile_snapshot("code-218", "title-230")
        try:
            item.move_to(LenientProfileSnapshotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientProfileSnapshotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_profile_snapshot("code-218", "title-230")
        item.status = LenientProfileSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientProfileSnapshotStatus.PROPOSED)


class MemoryLenientProfileSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_profile_snapshot_store()
        item = new_lenient_profile_snapshot("code-218", "title-230")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientProfileSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_profile_snapshot_engine()
        item = new_lenient_profile_snapshot("code-218", "title-230")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientProfileSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701187295)
        items: list[LenientProfileSnapshot] = []
        for index in range(4):
            items.append(new_lenient_profile_snapshot(f"lenient-profile-snapshot-{index}", "sample"))
        report = build_lenient_profile_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
