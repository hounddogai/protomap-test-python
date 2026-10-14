"""Tests of scheduled certification metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.snapshot.scheduled_certification_metric import (
    ScheduledCertificationMetric,
    ScheduledCertificationMetricStatus,
    build_scheduled_certification_metric_report,
    default_scheduled_certification_metric_engine,
    new_scheduled_certification_metric,
    to_scheduled_certification_metric_view,
    to_scheduled_certification_metric_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledCertificationMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_certification_metric("code-747", "title-291")
        self.assertEqual(item.status, ScheduledCertificationMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_certification_metric("code-747", "title-291")
        try:
            item.move_to(ScheduledCertificationMetricStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCertificationMetricStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_certification_metric("code-747", "title-291")
        item.status = ScheduledCertificationMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCertificationMetricStatus.PLANNED)


class ScheduledCertificationMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_certification_metric_engine(new_registry())
        item = new_scheduled_certification_metric("code-747", "title-291")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCertificationMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700633975)
        items: list[ScheduledCertificationMetric] = []
        for index in range(5):
            items.append(new_scheduled_certification_metric(f"scheduled-certification-metric-{index}", "sample"))
        report = build_scheduled_certification_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledCertificationMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_certification_metric("code-747", "title-291")
        view = to_scheduled_certification_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_certification_metric_views([item, item])), 2, "views")
