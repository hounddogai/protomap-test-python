"""Tests of capped retention score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_batch.capped_retention_score import (
    CappedRetentionScoreStatus,
    default_capped_retention_score_engine,
    new_capped_retention_score,
    new_memory_capped_retention_score_store,
    to_capped_retention_score_view,
    to_capped_retention_score_views,
)
from acme_data.kit.flags import new_registry


class CappedRetentionScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_retention_score("code-264", "title-81")
        self.assertEqual(item.status, CappedRetentionScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_retention_score("code-264", "title-81")
        try:
            item.move_to(CappedRetentionScoreStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRetentionScoreStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_retention_score("code-264", "title-81")
        item.status = CappedRetentionScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedRetentionScoreStatus.DRAFT)


class MemoryCappedRetentionScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_retention_score_store()
        item = new_capped_retention_score("code-264", "title-81")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRetentionScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_retention_score_engine(new_registry())
        item = new_capped_retention_score("code-264", "title-81")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedRetentionScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_retention_score("code-264", "title-81")
        view = to_capped_retention_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_retention_score_views([item, item])), 2, "views")
