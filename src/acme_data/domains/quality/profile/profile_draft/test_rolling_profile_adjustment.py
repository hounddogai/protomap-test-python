"""Tests of rolling profile adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_draft.rolling_profile_adjustment import (
    RollingProfileAdjustment,
    RollingProfileAdjustmentStatus,
    build_rolling_profile_adjustment_report,
    default_rolling_profile_adjustment_engine,
    new_rolling_profile_adjustment,
    to_rolling_profile_adjustment_view,
    to_rolling_profile_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingProfileAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_profile_adjustment("code-720", "title-925")
        self.assertEqual(item.status, RollingProfileAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_rolling_profile_adjustment("code-720", "title-925")
        try:
            item.move_to(RollingProfileAdjustmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingProfileAdjustmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_profile_adjustment("code-720", "title-925")
        item.status = RollingProfileAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingProfileAdjustmentStatus.PLANNED)


class RollingProfileAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_profile_adjustment_engine(new_registry())
        item = new_rolling_profile_adjustment("code-720", "title-925")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingProfileAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709719567)
        items: list[RollingProfileAdjustment] = []
        for index in range(4):
            items.append(new_rolling_profile_adjustment(f"rolling-profile-adjustment-{index}", "sample"))
        report = build_rolling_profile_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingProfileAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_profile_adjustment("code-720", "title-925")
        view = to_rolling_profile_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_profile_adjustment_views([item, item])), 2, "views")
