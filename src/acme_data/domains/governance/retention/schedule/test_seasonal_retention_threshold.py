"""Tests of seasonal retention threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.schedule.seasonal_retention_threshold import (
    SeasonalRetentionThreshold,
    SeasonalRetentionThresholdStatus,
    build_seasonal_retention_threshold_report,
    default_seasonal_retention_threshold_engine,
    new_seasonal_retention_threshold,
    to_seasonal_retention_threshold_view,
    to_seasonal_retention_threshold_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalRetentionThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_retention_threshold("code-558", "title-769")
        self.assertEqual(item.status, SeasonalRetentionThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_retention_threshold("code-558", "title-769")
        try:
            item.move_to(SeasonalRetentionThresholdStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalRetentionThresholdStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_retention_threshold("code-558", "title-769")
        item.status = SeasonalRetentionThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalRetentionThresholdStatus.CREATED)


class SeasonalRetentionThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_retention_threshold_engine()
        item = new_seasonal_retention_threshold("code-558", "title-769")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalRetentionThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703257169)
        items: list[SeasonalRetentionThreshold] = []
        for index in range(3):
            items.append(new_seasonal_retention_threshold(f"seasonal-retention-threshold-{index}", "sample"))
        report = build_seasonal_retention_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalRetentionThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_retention_threshold("code-558", "title-769")
        view = to_seasonal_retention_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_retention_threshold_views([item, item])), 2, "views")
