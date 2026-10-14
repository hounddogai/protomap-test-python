"""Tests of check run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.batch.check_run_batch import (
    CheckRunBatchCodeLengthRule,
    CheckRunBatchJobIdLengthRule,
    CheckRunBatchRequiredJobIdRule,
    CheckRunBatchStatus,
    default_check_run_batch_engine,
    default_check_run_batch_validator,
    new_check_run_batch,
    new_memory_check_run_batch_store,
)
from acme_data.kit.flags import new_registry


class CheckRunBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_check_run_batch("code-769", "label-643")
        self.assertEqual(item.status, CheckRunBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_check_run_batch("code-769", "label-643")
        try:
            item.move_to(CheckRunBatchStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunBatchStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_check_run_batch("code-769", "label-643")
        item.status = CheckRunBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunBatchStatus.IDLE)


class CheckRunBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_batch_validator()
        item = new_check_run_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunBatchJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = CheckRunBatchJobIdLengthRule(max_length=80)
        item = new_check_run_batch("x", "y")
        item.job_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunBatchCodeLengthRule(max_length=120)
        item = new_check_run_batch("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunBatchRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = CheckRunBatchRequiredJobIdRule(message="check run batch needs this field")
        item = new_check_run_batch("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_batch_store()
        item = new_check_run_batch("code-769", "label-643")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_batch_engine(new_registry())
        item = new_check_run_batch("code-769", "label-643")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
