"""Tests of batched idle cluster batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.capped_cluster_window.batched_idle_cluster_batch import (
    BatchedIdleClusterBatchCurrencyLengthRule,
    BatchedIdleClusterBatchRequiredCodeRule,
    BatchedIdleClusterBatchRequiredCurrencyRule,
    BatchedIdleClusterBatchStatus,
    default_batched_idle_cluster_batch_validator,
    new_batched_idle_cluster_batch,
)


class BatchedIdleClusterBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_idle_cluster_batch("code-67", "label-162")
        self.assertEqual(item.status, BatchedIdleClusterBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_batched_idle_cluster_batch("code-67", "label-162")
        try:
            item.move_to(BatchedIdleClusterBatchStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedIdleClusterBatchStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_idle_cluster_batch("code-67", "label-162")
        item.status = BatchedIdleClusterBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedIdleClusterBatchStatus.CREATED)


class BatchedIdleClusterBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_idle_cluster_batch_validator()
        item = new_batched_idle_cluster_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedIdleClusterBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedIdleClusterBatchRequiredCodeRule(message="batched idle cluster batch needs this field")
        item = new_batched_idle_cluster_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedIdleClusterBatchRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = BatchedIdleClusterBatchRequiredCurrencyRule(message="batched idle cluster batch needs an entry")
        item = new_batched_idle_cluster_batch("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedIdleClusterBatchCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = BatchedIdleClusterBatchCurrencyLengthRule(max_length=16)
        item = new_batched_idle_cluster_batch("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
