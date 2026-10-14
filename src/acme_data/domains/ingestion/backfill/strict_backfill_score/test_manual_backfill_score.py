"""Tests of manual backfill score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.strict_backfill_score.manual_backfill_score import (
    ManualBackfillScoreStatus,
    default_manual_backfill_score_engine,
    new_manual_backfill_score,
    new_memory_manual_backfill_score_store,
)


class ManualBackfillScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_backfill_score("code-298", "name-501")
        self.assertEqual(item.status, ManualBackfillScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_manual_backfill_score("code-298", "name-501")
        try:
            item.move_to(ManualBackfillScoreStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBackfillScoreStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_backfill_score("code-298", "name-501")
        item.status = ManualBackfillScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualBackfillScoreStatus.NEW)


class MemoryManualBackfillScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_backfill_score_store()
        item = new_manual_backfill_score("code-298", "name-501")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualBackfillScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_backfill_score_engine()
        item = new_manual_backfill_score("code-298", "name-501")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
