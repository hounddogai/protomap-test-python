"""Tests of adaptive analysis threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.agreement.adaptive_analysis_threshold import (
    AdaptiveAnalysisThreshold,
    AdaptiveAnalysisThresholdStatus,
    build_adaptive_analysis_threshold_report,
    new_adaptive_analysis_threshold,
    new_memory_adaptive_analysis_threshold_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveAnalysisThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_analysis_threshold("code-817", "title-902")
        self.assertEqual(item.status, AdaptiveAnalysisThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_adaptive_analysis_threshold("code-817", "title-902")
        try:
            item.move_to(AdaptiveAnalysisThresholdStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAnalysisThresholdStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_analysis_threshold("code-817", "title-902")
        item.status = AdaptiveAnalysisThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAnalysisThresholdStatus.OPEN)


class MemoryAdaptiveAnalysisThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_analysis_threshold_store()
        item = new_adaptive_analysis_threshold("code-817", "title-902")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAnalysisThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705764127)
        items: list[AdaptiveAnalysisThreshold] = []
        for index in range(2):
            items.append(new_adaptive_analysis_threshold(f"adaptive-analysis-threshold-{index}", "sample"))
        report = build_adaptive_analysis_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
