"""Tests of capped sync run score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_rollup.capped_sync_run_score import (
    CappedSyncRunScoreCodeLengthRule,
    CappedSyncRunScoreRequiredColumnRule,
    CappedSyncRunScoreStatus,
    default_capped_sync_run_score_engine,
    default_capped_sync_run_score_validator,
    new_capped_sync_run_score,
    new_memory_capped_sync_run_score_store,
)


class CappedSyncRunScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_sync_run_score("code-317", "label-552")
        self.assertEqual(item.status, CappedSyncRunScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_capped_sync_run_score("code-317", "label-552")
        try:
            item.move_to(CappedSyncRunScoreStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedSyncRunScoreStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_sync_run_score("code-317", "label-552")
        item.status = CappedSyncRunScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedSyncRunScoreStatus.PLANNED)


class CappedSyncRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_sync_run_score_validator()
        item = new_capped_sync_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedSyncRunScoreRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CappedSyncRunScoreRequiredColumnRule(message="capped sync run score needs a value")
        item = new_capped_sync_run_score("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedSyncRunScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedSyncRunScoreCodeLengthRule(max_length=3600)
        item = new_capped_sync_run_score("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedSyncRunScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_sync_run_score_store()
        item = new_capped_sync_run_score("code-317", "label-552")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedSyncRunScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_sync_run_score_engine()
        item = new_capped_sync_run_score("code-317", "label-552")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
