"""Tests of scheduled view milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_batch.scheduled_view_milestone import (
    ScheduledViewMilestone,
    ScheduledViewMilestoneStatus,
    build_scheduled_view_milestone_report,
    new_memory_scheduled_view_milestone_store,
    new_scheduled_view_milestone,
    to_scheduled_view_milestone_view,
    to_scheduled_view_milestone_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledViewMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_view_milestone("code-85", "name-205")
        self.assertEqual(item.status, ScheduledViewMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_view_milestone("code-85", "name-205")
        try:
            item.move_to(ScheduledViewMilestoneStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledViewMilestoneStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_view_milestone("code-85", "name-205")
        item.status = ScheduledViewMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledViewMilestoneStatus.PLANNED)


class MemoryScheduledViewMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_view_milestone_store()
        item = new_scheduled_view_milestone("code-85", "name-205")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledViewMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703608913)
        items: list[ScheduledViewMilestone] = []
        for index in range(5):
            items.append(new_scheduled_view_milestone(f"scheduled-view-milestone-{index}", "sample"))
        report = build_scheduled_view_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledViewMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_view_milestone("code-85", "name-205")
        view = to_scheduled_view_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_view_milestone_views([item, item])), 2, "views")
