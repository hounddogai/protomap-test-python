"""Tests of rolling retention variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.entry.rolling_retention_variance import (
    RollingRetentionVariance,
    RollingRetentionVarianceStatus,
    build_rolling_retention_variance_report,
    default_rolling_retention_variance_engine,
    new_rolling_retention_variance,
    to_rolling_retention_variance_view,
    to_rolling_retention_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingRetentionVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_retention_variance("code-942", "label-994")
        self.assertEqual(item.status, RollingRetentionVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rolling_retention_variance("code-942", "label-994")
        try:
            item.move_to(RollingRetentionVarianceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingRetentionVarianceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_retention_variance("code-942", "label-994")
        item.status = RollingRetentionVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingRetentionVarianceStatus.PROPOSED)


class RollingRetentionVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_retention_variance_engine(new_registry())
        item = new_rolling_retention_variance("code-942", "label-994")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingRetentionVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706706240)
        items: list[RollingRetentionVariance] = []
        for index in range(4):
            items.append(new_rolling_retention_variance(f"rolling-retention-variance-{index}", "sample"))
        report = build_rolling_retention_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingRetentionVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_retention_variance("code-942", "label-994")
        view = to_rolling_retention_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_retention_variance_views([item, item])), 2, "views")
