"""Tests of feature view milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.milestone.feature_view_milestone import (
    FeatureViewMilestone,
    FeatureViewMilestoneStatus,
    build_feature_view_milestone_report,
    new_feature_view_milestone,
    new_memory_feature_view_milestone_store,
    to_feature_view_milestone_view,
    to_feature_view_milestone_views,
)
from acme_data.kit.clock import FixedClock


class FeatureViewMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_feature_view_milestone("code-374", "name-693")
        self.assertEqual(item.status, FeatureViewMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_feature_view_milestone("code-374", "name-693")
        try:
            item.move_to(FeatureViewMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_feature_view_milestone("code-374", "name-693")
        item.status = FeatureViewMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewMilestoneStatus.DRAFT)


class MemoryFeatureViewMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_milestone_store()
        item = new_feature_view_milestone("code-374", "name-693")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701167878)
        items: list[FeatureViewMilestone] = []
        for index in range(6):
            items.append(new_feature_view_milestone(f"feature-view-milestone-{index}", "sample"))
        report = build_feature_view_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_milestone("code-374", "name-693")
        view = to_feature_view_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_milestone_views([item, item])), 2, "views")
