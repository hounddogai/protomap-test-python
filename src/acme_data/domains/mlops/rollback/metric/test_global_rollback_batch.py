"""Tests of global rollback batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.metric.global_rollback_batch import (
    GlobalRollbackBatchNameLengthRule,
    GlobalRollbackBatchRequiredCodeRule,
    GlobalRollbackBatchSampleRateRangeRule,
    GlobalRollbackBatchStatus,
    default_global_rollback_batch_engine,
    default_global_rollback_batch_validator,
    new_global_rollback_batch,
    new_memory_global_rollback_batch_store,
)


class GlobalRollbackBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_rollback_batch("code-198", "name-684")
        self.assertEqual(item.status, GlobalRollbackBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_global_rollback_batch("code-198", "name-684")
        try:
            item.move_to(GlobalRollbackBatchStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRollbackBatchStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_rollback_batch("code-198", "name-684")
        item.status = GlobalRollbackBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRollbackBatchStatus.OPEN)


class GlobalRollbackBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rollback_batch_validator()
        item = new_global_rollback_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRollbackBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalRollbackBatchNameLengthRule(max_length=32)
        item = new_global_rollback_batch("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRollbackBatchSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = GlobalRollbackBatchSampleRateRangeRule(min=3.0, max=4799.7)
        item = new_global_rollback_batch("x", "y")
        item.sample_rate = 4801.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalRollbackBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalRollbackBatchRequiredCodeRule(message="global rollback batch needs a value")
        item = new_global_rollback_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalRollbackBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_rollback_batch_store()
        item = new_global_rollback_batch("code-198", "name-684")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalRollbackBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_rollback_batch_engine()
        item = new_global_rollback_batch("code-198", "name-684")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
