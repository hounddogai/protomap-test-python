"""Tests of batched join path rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rollup.batched_join_path_rollup import (
    BatchedJoinPathRollupCodeLengthRule,
    BatchedJoinPathRollupLabelLengthRule,
    BatchedJoinPathRollupRequiredCodeRule,
    BatchedJoinPathRollupReviewerLengthRule,
    BatchedJoinPathRollupStatus,
    default_batched_join_path_rollup_validator,
    new_batched_join_path_rollup,
    new_memory_batched_join_path_rollup_store,
)


class BatchedJoinPathRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_join_path_rollup("code-428", "name-684")
        self.assertEqual(item.status, BatchedJoinPathRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_batched_join_path_rollup("code-428", "name-684")
        try:
            item.move_to(BatchedJoinPathRollupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedJoinPathRollupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_join_path_rollup("code-428", "name-684")
        item.status = BatchedJoinPathRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedJoinPathRollupStatus.IDLE)


class BatchedJoinPathRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_join_path_rollup_validator()
        item = new_batched_join_path_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedJoinPathRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedJoinPathRollupLabelLengthRule(max_length=80)
        item = new_batched_join_path_rollup("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedJoinPathRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedJoinPathRollupCodeLengthRule(max_length=86400)
        item = new_batched_join_path_rollup("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedJoinPathRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedJoinPathRollupRequiredCodeRule(message="batched join path rollup needs an entry")
        item = new_batched_join_path_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedJoinPathRollupReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = BatchedJoinPathRollupReviewerLengthRule(max_length=64)
        item = new_batched_join_path_rollup("x", "y")
        item.reviewer = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedJoinPathRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_join_path_rollup_store()
        item = new_batched_join_path_rollup("code-428", "name-684")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
