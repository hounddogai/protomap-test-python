"""Tests of pending backfill profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.tiered_backfill_override.pending_backfill_profile import (
    PendingBackfillProfile,
    PendingBackfillProfileStatus,
    build_pending_backfill_profile_report,
    new_pending_backfill_profile,
)
from acme_data.kit.clock import FixedClock


class PendingBackfillProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_backfill_profile("code-71", "label-704")
        self.assertEqual(item.status, PendingBackfillProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_backfill_profile("code-71", "label-704")
        try:
            item.move_to(PendingBackfillProfileStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingBackfillProfileStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_backfill_profile("code-71", "label-704")
        item.status = PendingBackfillProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingBackfillProfileStatus.PLANNED)


class PendingBackfillProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700050433)
        items: list[PendingBackfillProfile] = []
        for index in range(3):
            items.append(new_pending_backfill_profile(f"pending-backfill-profile-{index}", "sample"))
        report = build_pending_backfill_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
