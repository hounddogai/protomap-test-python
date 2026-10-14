"""Tests of capped mapping review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.global_mapping_budget.capped_mapping_review import (
    CappedMappingReviewStatus,
    default_capped_mapping_review_engine,
    new_capped_mapping_review,
    new_memory_capped_mapping_review_store,
)


class CappedMappingReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_mapping_review("code-559", "title-378")
        self.assertEqual(item.status, CappedMappingReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_mapping_review("code-559", "title-378")
        try:
            item.move_to(CappedMappingReviewStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMappingReviewStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_mapping_review("code-559", "title-378")
        item.status = CappedMappingReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedMappingReviewStatus.PLANNED)


class MemoryCappedMappingReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_mapping_review_store()
        item = new_capped_mapping_review("code-559", "title-378")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedMappingReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_mapping_review_engine()
        item = new_capped_mapping_review("code-559", "title-378")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
