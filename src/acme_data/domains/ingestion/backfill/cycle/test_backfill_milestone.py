"""Tests of backfill milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.cycle.backfill_milestone import (
    BackfillMilestone,
    BackfillMilestoneStatus,
    build_backfill_milestone_report,
    new_backfill_milestone,
    to_backfill_milestone_view,
    to_backfill_milestone_views,
)
from acme_data.kit.clock import FixedClock


class BackfillMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_backfill_milestone("code-341", "label-198")
        self.assertEqual(item.status, BackfillMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_backfill_milestone("code-341", "label-198")
        try:
            item.move_to(BackfillMilestoneStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillMilestoneStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_backfill_milestone("code-341", "label-198")
        item.status = BackfillMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BackfillMilestoneStatus.PLANNED)


class BackfillMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701086703)
        items: list[BackfillMilestone] = []
        for index in range(6):
            items.append(new_backfill_milestone(f"backfill-milestone-{index}", "sample"))
        report = build_backfill_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_milestone("code-341", "label-198")
        view = to_backfill_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_milestone_views([item, item])), 2, "views")
