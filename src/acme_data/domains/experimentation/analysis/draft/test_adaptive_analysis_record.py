"""Tests of adaptive analysis record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.draft.adaptive_analysis_record import (
    AdaptiveAnalysisRecordStatus,
    default_adaptive_analysis_record_engine,
    new_adaptive_analysis_record,
    new_memory_adaptive_analysis_record_store,
    to_adaptive_analysis_record_view,
    to_adaptive_analysis_record_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveAnalysisRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_analysis_record("code-99", "name-97")
        self.assertEqual(item.status, AdaptiveAnalysisRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_adaptive_analysis_record("code-99", "name-97")
        try:
            item.move_to(AdaptiveAnalysisRecordStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveAnalysisRecordStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_analysis_record("code-99", "name-97")
        item.status = AdaptiveAnalysisRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveAnalysisRecordStatus.PROPOSED)


class MemoryAdaptiveAnalysisRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_analysis_record_store()
        item = new_adaptive_analysis_record("code-99", "name-97")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveAnalysisRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_analysis_record_engine(new_registry())
        item = new_adaptive_analysis_record("code-99", "name-97")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveAnalysisRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_analysis_record("code-99", "name-97")
        view = to_adaptive_analysis_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_analysis_record_views([item, item])), 2, "views")
