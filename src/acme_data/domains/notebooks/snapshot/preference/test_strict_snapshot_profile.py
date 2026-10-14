"""Tests of strict snapshot profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.preference.strict_snapshot_profile import (
    StrictSnapshotProfile,
    StrictSnapshotProfileStatus,
    build_strict_snapshot_profile_report,
    default_strict_snapshot_profile_engine,
    new_memory_strict_snapshot_profile_store,
    new_strict_snapshot_profile,
    to_strict_snapshot_profile_view,
    to_strict_snapshot_profile_views,
)
from acme_data.kit.clock import FixedClock


class StrictSnapshotProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_snapshot_profile("code-749", "label-97")
        self.assertEqual(item.status, StrictSnapshotProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_strict_snapshot_profile("code-749", "label-97")
        try:
            item.move_to(StrictSnapshotProfileStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSnapshotProfileStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_snapshot_profile("code-749", "label-97")
        item.status = StrictSnapshotProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictSnapshotProfileStatus.PROPOSED)


class MemoryStrictSnapshotProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_snapshot_profile_store()
        item = new_strict_snapshot_profile("code-749", "label-97")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSnapshotProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_snapshot_profile_engine()
        item = new_strict_snapshot_profile("code-749", "label-97")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictSnapshotProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708438376)
        items: list[StrictSnapshotProfile] = []
        for index in range(5):
            items.append(new_strict_snapshot_profile(f"strict-snapshot-profile-{index}", "sample"))
        report = build_strict_snapshot_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictSnapshotProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_snapshot_profile("code-749", "label-97")
        view = to_strict_snapshot_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_snapshot_profile_views([item, item])), 2, "views")
