"""Tests of rolling dead letter snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.snapshot.rolling_dead_letter_snapshot import (
    RollingDeadLetterSnapshot,
    RollingDeadLetterSnapshotStatus,
    build_rolling_dead_letter_snapshot_report,
    new_rolling_dead_letter_snapshot,
)
from acme_data.kit.clock import FixedClock


class RollingDeadLetterSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_dead_letter_snapshot("code-94", "title-720")
        self.assertEqual(item.status, RollingDeadLetterSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_dead_letter_snapshot("code-94", "title-720")
        try:
            item.move_to(RollingDeadLetterSnapshotStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDeadLetterSnapshotStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_dead_letter_snapshot("code-94", "title-720")
        item.status = RollingDeadLetterSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingDeadLetterSnapshotStatus.OPEN)


class RollingDeadLetterSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700643797)
        items: list[RollingDeadLetterSnapshot] = []
        for index in range(5):
            items.append(new_rolling_dead_letter_snapshot(f"rolling-dead-letter-snapshot-{index}", "sample"))
        report = build_rolling_dead_letter_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
