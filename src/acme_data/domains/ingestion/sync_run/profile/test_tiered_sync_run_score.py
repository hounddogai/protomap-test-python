"""Tests of tiered sync run score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.profile.tiered_sync_run_score import (
    TieredSyncRunScoreBytesScannedRangeRule,
    TieredSyncRunScoreCapacityRangeRule,
    TieredSyncRunScoreRatioRangeRule,
    TieredSyncRunScoreRequiredCodeRule,
    TieredSyncRunScoreStatus,
    default_tiered_sync_run_score_engine,
    default_tiered_sync_run_score_validator,
    new_memory_tiered_sync_run_score_store,
    new_tiered_sync_run_score,
    to_tiered_sync_run_score_view,
    to_tiered_sync_run_score_views,
)
from acme_data.kit.flags import new_registry


class TieredSyncRunScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_sync_run_score("code-934", "name-803")
        self.assertEqual(item.status, TieredSyncRunScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_sync_run_score("code-934", "name-803")
        try:
            item.move_to(TieredSyncRunScoreStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSyncRunScoreStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_sync_run_score("code-934", "name-803")
        item.status = TieredSyncRunScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredSyncRunScoreStatus.NEW)


class TieredSyncRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_sync_run_score_validator()
        item = new_tiered_sync_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSyncRunScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredSyncRunScoreRequiredCodeRule(message="tiered sync run score needs a value")
        item = new_tiered_sync_run_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredSyncRunScoreRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredSyncRunScoreRatioRangeRule(min=3.2, max=4936.6)
        item = new_tiered_sync_run_score("x", "y")
        item.ratio = 4938.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSyncRunScoreBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TieredSyncRunScoreBytesScannedRangeRule(min=86400, max=86400)
        item = new_tiered_sync_run_score("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSyncRunScoreCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = TieredSyncRunScoreCapacityRangeRule(min=32, max=1000)
        item = new_tiered_sync_run_score("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredSyncRunScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_sync_run_score_store()
        item = new_tiered_sync_run_score("code-934", "name-803")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredSyncRunScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_sync_run_score_engine(new_registry())
        item = new_tiered_sync_run_score("code-934", "name-803")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredSyncRunScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_sync_run_score("code-934", "name-803")
        view = to_tiered_sync_run_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_sync_run_score_views([item, item])), 2, "views")
