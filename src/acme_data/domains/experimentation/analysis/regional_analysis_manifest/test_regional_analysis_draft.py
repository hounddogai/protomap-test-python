"""Tests of regional analysis draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.regional_analysis_manifest.regional_analysis_draft import (
    RegionalAnalysisDraftStatus,
    default_regional_analysis_draft_engine,
    new_memory_regional_analysis_draft_store,
    new_regional_analysis_draft,
)
from acme_data.kit.flags import new_registry


class RegionalAnalysisDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_analysis_draft("code-938", "name-870")
        self.assertEqual(item.status, RegionalAnalysisDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_regional_analysis_draft("code-938", "name-870")
        try:
            item.move_to(RegionalAnalysisDraftStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAnalysisDraftStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_analysis_draft("code-938", "name-870")
        item.status = RegionalAnalysisDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAnalysisDraftStatus.PLANNED)


class MemoryRegionalAnalysisDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_analysis_draft_store()
        item = new_regional_analysis_draft("code-938", "name-870")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalAnalysisDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_analysis_draft_engine(new_registry())
        item = new_regional_analysis_draft("code-938", "name-870")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
