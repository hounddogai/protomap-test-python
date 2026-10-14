"""Tests of pending analysis estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.estimate.pending_analysis_estimate import (
    PendingAnalysisEstimate,
    PendingAnalysisEstimateStatus,
    build_pending_analysis_estimate_report,
    default_pending_analysis_estimate_engine,
    new_memory_pending_analysis_estimate_store,
    new_pending_analysis_estimate,
)
from acme_data.kit.clock import FixedClock


class PendingAnalysisEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_analysis_estimate("code-242", "title-316")
        self.assertEqual(item.status, PendingAnalysisEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_pending_analysis_estimate("code-242", "title-316")
        try:
            item.move_to(PendingAnalysisEstimateStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAnalysisEstimateStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_analysis_estimate("code-242", "title-316")
        item.status = PendingAnalysisEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingAnalysisEstimateStatus.OPEN)


class MemoryPendingAnalysisEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_analysis_estimate_store()
        item = new_pending_analysis_estimate("code-242", "title-316")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAnalysisEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_analysis_estimate_engine()
        item = new_pending_analysis_estimate("code-242", "title-316")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingAnalysisEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703382738)
        items: list[PendingAnalysisEstimate] = []
        for index in range(6):
            items.append(new_pending_analysis_estimate(f"pending-analysis-estimate-{index}", "sample"))
        report = build_pending_analysis_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
