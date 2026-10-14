"""Tests of tiered analysis notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.notice.tiered_analysis_notice import (
    TieredAnalysisNoticeStatus,
    default_tiered_analysis_notice_engine,
    new_memory_tiered_analysis_notice_store,
    new_tiered_analysis_notice,
)


class TieredAnalysisNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_analysis_notice("code-929", "name-842")
        self.assertEqual(item.status, TieredAnalysisNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_analysis_notice("code-929", "name-842")
        try:
            item.move_to(TieredAnalysisNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredAnalysisNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_analysis_notice("code-929", "name-842")
        item.status = TieredAnalysisNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredAnalysisNoticeStatus.PROPOSED)


class MemoryTieredAnalysisNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_analysis_notice_store()
        item = new_tiered_analysis_notice("code-929", "name-842")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredAnalysisNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_analysis_notice_engine()
        item = new_tiered_analysis_notice("code-929", "name-842")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
