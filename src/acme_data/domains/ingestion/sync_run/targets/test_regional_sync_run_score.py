"""Tests of regional sync run score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.targets.regional_sync_run_score import (
    RegionalSyncRunScoreStatus,
    default_regional_sync_run_score_engine,
    new_memory_regional_sync_run_score_store,
    new_regional_sync_run_score,
    to_regional_sync_run_score_view,
    to_regional_sync_run_score_views,
)


class RegionalSyncRunScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_sync_run_score("code-112", "label-701")
        self.assertEqual(item.status, RegionalSyncRunScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_sync_run_score("code-112", "label-701")
        try:
            item.move_to(RegionalSyncRunScoreStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSyncRunScoreStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_sync_run_score("code-112", "label-701")
        item.status = RegionalSyncRunScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSyncRunScoreStatus.REQUESTED)


class MemoryRegionalSyncRunScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_sync_run_score_store()
        item = new_regional_sync_run_score("code-112", "label-701")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalSyncRunScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_sync_run_score_engine()
        item = new_regional_sync_run_score("code-112", "label-701")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalSyncRunScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_sync_run_score("code-112", "label-701")
        view = to_regional_sync_run_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_sync_run_score_views([item, item])), 2, "views")
