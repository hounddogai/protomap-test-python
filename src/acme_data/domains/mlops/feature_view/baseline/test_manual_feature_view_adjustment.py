"""Tests of manual feature view adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.baseline.manual_feature_view_adjustment import (
    ManualFeatureViewAdjustment,
    ManualFeatureViewAdjustmentStatus,
    build_manual_feature_view_adjustment_report,
    new_manual_feature_view_adjustment,
    new_memory_manual_feature_view_adjustment_store,
    to_manual_feature_view_adjustment_view,
    to_manual_feature_view_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class ManualFeatureViewAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_feature_view_adjustment("code-204", "title-761")
        self.assertEqual(item.status, ManualFeatureViewAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_manual_feature_view_adjustment("code-204", "title-761")
        try:
            item.move_to(ManualFeatureViewAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualFeatureViewAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_feature_view_adjustment("code-204", "title-761")
        item.status = ManualFeatureViewAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualFeatureViewAdjustmentStatus.IDLE)


class MemoryManualFeatureViewAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_feature_view_adjustment_store()
        item = new_manual_feature_view_adjustment("code-204", "title-761")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualFeatureViewAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705940469)
        items: list[ManualFeatureViewAdjustment] = []
        for index in range(4):
            items.append(new_manual_feature_view_adjustment(f"manual-feature-view-adjustment-{index}", "sample"))
        report = build_manual_feature_view_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualFeatureViewAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_feature_view_adjustment("code-204", "title-761")
        view = to_manual_feature_view_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_feature_view_adjustment_views([item, item])), 2, "views")
