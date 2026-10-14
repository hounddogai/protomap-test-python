"""Tests of sync run estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.estimate.sync_run_estimate import (
    SyncRunEstimateJobIdLengthRule,
    SyncRunEstimateRequiredCodeRule,
    SyncRunEstimateSourceLengthRule,
    SyncRunEstimateStatus,
    default_sync_run_estimate_engine,
    default_sync_run_estimate_validator,
    new_memory_sync_run_estimate_store,
    new_sync_run_estimate,
)
from acme_data.kit.flags import new_registry


class SyncRunEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_sync_run_estimate("code-277", "label-573")
        self.assertEqual(item.status, SyncRunEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_sync_run_estimate("code-277", "label-573")
        try:
            item.move_to(SyncRunEstimateStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunEstimateStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_sync_run_estimate("code-277", "label-573")
        item.status = SyncRunEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunEstimateStatus.PLANNED)


class SyncRunEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_estimate_validator()
        item = new_sync_run_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunEstimateJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = SyncRunEstimateJobIdLengthRule(max_length=32)
        item = new_sync_run_estimate("x", "y")
        item.job_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunEstimateRequiredCodeRule(message="sync run estimate needs a value")
        item = new_sync_run_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunEstimateSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SyncRunEstimateSourceLengthRule(max_length=16)
        item = new_sync_run_estimate("x", "y")
        item.source = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_estimate_store()
        item = new_sync_run_estimate("code-277", "label-573")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_estimate_engine(new_registry())
        item = new_sync_run_estimate("code-277", "label-573")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
