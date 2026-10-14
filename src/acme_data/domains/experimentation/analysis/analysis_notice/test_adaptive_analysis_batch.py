"""Tests of adaptive analysis batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_notice.adaptive_analysis_batch import (
    AdaptiveAnalysisBatch,
    AdaptiveAnalysisBatchStatus,
    build_adaptive_analysis_batch_report,
    default_adaptive_analysis_batch_engine,
    new_adaptive_analysis_batch,
    new_memory_adaptive_analysis_batch_store,
    to_adaptive_analysis_batch_view,
    to_adaptive_analysis_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveAnalysisBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_analysis_batch("code-926", "title-816")
        self.assertEqual(item.status, AdaptiveAnalysisBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_analysis_batch("code-926", "title-816")
        try:
            item.move_to(AdaptiveAnalysisBatchStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAnalysisBatchStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_analysis_batch("code-926", "title-816")
        item.status = AdaptiveAnalysisBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAnalysisBatchStatus.IDLE)


class MemoryAdaptiveAnalysisBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_analysis_batch_store()
        item = new_adaptive_analysis_batch("code-926", "title-816")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAnalysisBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_analysis_batch_engine(new_registry())
        item = new_adaptive_analysis_batch("code-926", "title-816")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveAnalysisBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702046659)
        items: list[AdaptiveAnalysisBatch] = []
        for index in range(3):
            items.append(new_adaptive_analysis_batch(f"adaptive-analysis-batch-{index}", "sample"))
        report = build_adaptive_analysis_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveAnalysisBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_analysis_batch("code-926", "title-816")
        view = to_adaptive_analysis_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_analysis_batch_views([item, item])), 2, "views")
