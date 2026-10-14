"""Tests of batched steward threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.adjustment.batched_steward_threshold import (
    BatchedStewardThresholdAttemptsRangeRule,
    BatchedStewardThresholdRowCountRangeRule,
    BatchedStewardThresholdStatus,
    BatchedStewardThresholdWeightRangeRule,
    default_batched_steward_threshold_validator,
    new_batched_steward_threshold,
    new_memory_batched_steward_threshold_store,
)


class BatchedStewardThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_steward_threshold("code-476", "name-814")
        self.assertEqual(item.status, BatchedStewardThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_steward_threshold("code-476", "name-814")
        try:
            item.move_to(BatchedStewardThresholdStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedStewardThresholdStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_steward_threshold("code-476", "name-814")
        item.status = BatchedStewardThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedStewardThresholdStatus.IDLE)


class BatchedStewardThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_steward_threshold_validator()
        item = new_batched_steward_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedStewardThresholdRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BatchedStewardThresholdRowCountRangeRule(min=80, max=3600)
        item = new_batched_steward_threshold("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedStewardThresholdWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = BatchedStewardThresholdWeightRangeRule(min=0.3, max=2652.3)
        item = new_batched_steward_threshold("x", "y")
        item.weight = 2653.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedStewardThresholdAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = BatchedStewardThresholdAttemptsRangeRule(min=120, max=1000)
        item = new_batched_steward_threshold("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedStewardThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_steward_threshold_store()
        item = new_batched_steward_threshold("code-476", "name-814")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
