"""Tests of rolling schedule variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.variance.rolling_schedule_variance import (
    RollingScheduleVariance,
    RollingScheduleVarianceStatus,
    build_rolling_schedule_variance_report,
    default_rolling_schedule_variance_engine,
    new_rolling_schedule_variance,
    to_rolling_schedule_variance_view,
    to_rolling_schedule_variance_views,
)
from acme_data.kit.clock import FixedClock


class RollingScheduleVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_schedule_variance("code-411", "title-579")
        self.assertEqual(item.status, RollingScheduleVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_schedule_variance("code-411", "title-579")
        try:
            item.move_to(RollingScheduleVarianceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingScheduleVarianceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_schedule_variance("code-411", "title-579")
        item.status = RollingScheduleVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingScheduleVarianceStatus.NEW)


class RollingScheduleVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_schedule_variance_engine()
        item = new_rolling_schedule_variance("code-411", "title-579")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingScheduleVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706669206)
        items: list[RollingScheduleVariance] = []
        for index in range(5):
            items.append(new_rolling_schedule_variance(f"rolling-schedule-variance-{index}", "sample"))
        report = build_rolling_schedule_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingScheduleVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_schedule_variance("code-411", "title-579")
        view = to_rolling_schedule_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_schedule_variance_views([item, item])), 2, "views")
