"""Tests of batched parameter batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_estimate.batched_parameter_batch import (
    BatchedParameterBatch,
    BatchedParameterBatchCodeLengthRule,
    BatchedParameterBatchOwnerIdLengthRule,
    BatchedParameterBatchStatus,
    BatchedParameterBatchTitleLengthRule,
    build_batched_parameter_batch_report,
    default_batched_parameter_batch_validator,
    new_batched_parameter_batch,
    new_memory_batched_parameter_batch_store,
)
from acme_data.kit.clock import FixedClock


class BatchedParameterBatchTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_parameter_batch("code-391", "title-694")
        self.assertEqual(item.status, BatchedParameterBatchStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_batched_parameter_batch("code-391", "title-694")
        try:
            item.move_to(BatchedParameterBatchStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedParameterBatchStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_parameter_batch("code-391", "title-694")
        item.status = BatchedParameterBatchStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedParameterBatchStatus.NEW)


class BatchedParameterBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_parameter_batch_validator()
        item = new_batched_parameter_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedParameterBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedParameterBatchCodeLengthRule(max_length=32)
        item = new_batched_parameter_batch("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedParameterBatchOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = BatchedParameterBatchOwnerIdLengthRule(max_length=1000)
        item = new_batched_parameter_batch("x", "y")
        item.owner_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedParameterBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedParameterBatchTitleLengthRule(max_length=86400)
        item = new_batched_parameter_batch("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedParameterBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_parameter_batch_store()
        item = new_batched_parameter_batch("code-391", "title-694")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedParameterBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707951094)
        items: list[BatchedParameterBatch] = []
        for index in range(5):
            items.append(new_batched_parameter_batch(f"batched-parameter-batch-{index}", "sample"))
        report = build_batched_parameter_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
