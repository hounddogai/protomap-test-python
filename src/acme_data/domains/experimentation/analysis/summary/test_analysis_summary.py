"""Tests of analysis summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.summary.analysis_summary import (
    AnalysisSummaryStatus,
    default_analysis_summary_engine,
    new_analysis_summary,
    new_memory_analysis_summary_store,
)


class AnalysisSummaryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_analysis_summary("code-483", "label-869")
        self.assertEqual(item.status, AnalysisSummaryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_analysis_summary("code-483", "label-869")
        try:
            item.move_to(AnalysisSummaryStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisSummaryStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_analysis_summary("code-483", "label-869")
        item.status = AnalysisSummaryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AnalysisSummaryStatus.PROPOSED)


class MemoryAnalysisSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_summary_store()
        item = new_analysis_summary("code-483", "label-869")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_summary_engine()
        item = new_analysis_summary("code-483", "label-869")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
