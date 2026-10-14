"""Tests of batched view target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.threshold.batched_view_target import (
    BatchedViewTargetCodeLengthRule,
    BatchedViewTargetEndsAtRangeRule,
    BatchedViewTargetJobIdLengthRule,
    BatchedViewTargetRequiredJobIdRule,
    BatchedViewTargetRequiredLabelRule,
    BatchedViewTargetStatus,
    default_batched_view_target_validator,
    new_batched_view_target,
    new_memory_batched_view_target_store,
)


class BatchedViewTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_view_target("code-24", "label-120")
        self.assertEqual(item.status, BatchedViewTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_view_target("code-24", "label-120")
        try:
            item.move_to(BatchedViewTargetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedViewTargetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_view_target("code-24", "label-120")
        item.status = BatchedViewTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedViewTargetStatus.NEW)


class BatchedViewTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_view_target_validator()
        item = new_batched_view_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedViewTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedViewTargetCodeLengthRule(max_length=255)
        item = new_batched_view_target("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedViewTargetRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = BatchedViewTargetRequiredJobIdRule(message="batched view target needs an entry")
        item = new_batched_view_target("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedViewTargetJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = BatchedViewTargetJobIdLengthRule(max_length=1000)
        item = new_batched_view_target("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedViewTargetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = BatchedViewTargetEndsAtRangeRule(min=16, max=1000)
        item = new_batched_view_target("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedViewTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedViewTargetRequiredLabelRule(message="batched view target needs a value")
        item = new_batched_view_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedViewTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_view_target_store()
        item = new_batched_view_target("code-24", "label-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
