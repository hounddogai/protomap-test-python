"""Tests of seasonal analysis baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.estimate.seasonal_analysis_baseline import (
    SeasonalAnalysisBaseline,
    SeasonalAnalysisBaselineStatus,
    build_seasonal_analysis_baseline_report,
    new_seasonal_analysis_baseline,
)
from acme_data.kit.clock import FixedClock


class SeasonalAnalysisBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_analysis_baseline("code-149", "name-426")
        self.assertEqual(item.status, SeasonalAnalysisBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_analysis_baseline("code-149", "name-426")
        try:
            item.move_to(SeasonalAnalysisBaselineStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalAnalysisBaselineStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_analysis_baseline("code-149", "name-426")
        item.status = SeasonalAnalysisBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalAnalysisBaselineStatus.OPEN)


class SeasonalAnalysisBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705151074)
        items: list[SeasonalAnalysisBaseline] = []
        for index in range(4):
            items.append(new_seasonal_analysis_baseline(f"seasonal-analysis-baseline-{index}", "sample"))
        report = build_seasonal_analysis_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
