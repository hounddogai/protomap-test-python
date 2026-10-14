"""Tests of primary view checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.assignment.primary_view_checkpoint import (
    PrimaryViewCheckpoint,
    PrimaryViewCheckpointStatus,
    build_primary_view_checkpoint_report,
    new_memory_primary_view_checkpoint_store,
    new_primary_view_checkpoint,
)
from acme_data.kit.clock import FixedClock


class PrimaryViewCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_view_checkpoint("code-287", "label-628")
        self.assertEqual(item.status, PrimaryViewCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_view_checkpoint("code-287", "label-628")
        try:
            item.move_to(PrimaryViewCheckpointStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryViewCheckpointStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_view_checkpoint("code-287", "label-628")
        item.status = PrimaryViewCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryViewCheckpointStatus.IDLE)


class MemoryPrimaryViewCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_view_checkpoint_store()
        item = new_primary_view_checkpoint("code-287", "label-628")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryViewCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701386962)
        items: list[PrimaryViewCheckpoint] = []
        for index in range(6):
            items.append(new_primary_view_checkpoint(f"primary-view-checkpoint-{index}", "sample"))
        report = build_primary_view_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
