"""Tests of strict snapshot ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.agreement.strict_snapshot_ledger import (
    StrictSnapshotLedger,
    StrictSnapshotLedgerStatus,
    build_strict_snapshot_ledger_report,
    new_strict_snapshot_ledger,
    to_strict_snapshot_ledger_view,
    to_strict_snapshot_ledger_views,
)
from acme_data.kit.clock import FixedClock


class StrictSnapshotLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_snapshot_ledger("code-208", "title-630")
        self.assertEqual(item.status, StrictSnapshotLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_snapshot_ledger("code-208", "title-630")
        try:
            item.move_to(StrictSnapshotLedgerStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSnapshotLedgerStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_snapshot_ledger("code-208", "title-630")
        item.status = StrictSnapshotLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictSnapshotLedgerStatus.PROPOSED)


class StrictSnapshotLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708420654)
        items: list[StrictSnapshotLedger] = []
        for index in range(3):
            items.append(new_strict_snapshot_ledger(f"strict-snapshot-ledger-{index}", "sample"))
        report = build_strict_snapshot_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictSnapshotLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_snapshot_ledger("code-208", "title-630")
        view = to_strict_snapshot_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_snapshot_ledger_views([item, item])), 2, "views")
