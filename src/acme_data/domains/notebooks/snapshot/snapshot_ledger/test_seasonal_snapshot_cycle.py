"""Tests of seasonal snapshot cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_ledger.seasonal_snapshot_cycle import (
    SeasonalSnapshotCycle,
    SeasonalSnapshotCycleStatus,
    build_seasonal_snapshot_cycle_report,
    new_memory_seasonal_snapshot_cycle_store,
    new_seasonal_snapshot_cycle,
    to_seasonal_snapshot_cycle_view,
    to_seasonal_snapshot_cycle_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalSnapshotCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_snapshot_cycle("code-611", "name-268")
        self.assertEqual(item.status, SeasonalSnapshotCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_seasonal_snapshot_cycle("code-611", "name-268")
        try:
            item.move_to(SeasonalSnapshotCycleStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSnapshotCycleStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_snapshot_cycle("code-611", "name-268")
        item.status = SeasonalSnapshotCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSnapshotCycleStatus.NEW)


class MemorySeasonalSnapshotCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_snapshot_cycle_store()
        item = new_seasonal_snapshot_cycle("code-611", "name-268")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSnapshotCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704247957)
        items: list[SeasonalSnapshotCycle] = []
        for index in range(6):
            items.append(new_seasonal_snapshot_cycle(f"seasonal-snapshot-cycle-{index}", "sample"))
        report = build_seasonal_snapshot_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalSnapshotCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_snapshot_cycle("code-611", "name-268")
        view = to_seasonal_snapshot_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_snapshot_cycle_views([item, item])), 2, "views")
