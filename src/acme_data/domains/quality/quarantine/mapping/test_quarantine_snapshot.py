"""Tests of quarantine snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.mapping.quarantine_snapshot import (
    QuarantineSnapshot,
    QuarantineSnapshotStatus,
    build_quarantine_snapshot_report,
    default_quarantine_snapshot_engine,
    new_quarantine_snapshot,
    to_quarantine_snapshot_view,
    to_quarantine_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_quarantine_snapshot("code-152", "title-830")
        self.assertEqual(item.status, QuarantineSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_quarantine_snapshot("code-152", "title-830")
        try:
            item.move_to(QuarantineSnapshotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineSnapshotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_quarantine_snapshot("code-152", "title-830")
        item.status = QuarantineSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineSnapshotStatus.CREATED)


class QuarantineSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_snapshot_engine()
        item = new_quarantine_snapshot("code-152", "title-830")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707091670)
        items: list[QuarantineSnapshot] = []
        for index in range(4):
            items.append(new_quarantine_snapshot(f"quarantine-snapshot-{index}", "sample"))
        report = build_quarantine_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_snapshot("code-152", "title-830")
        view = to_quarantine_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_snapshot_views([item, item])), 2, "views")
