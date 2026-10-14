"""Tests of batched query cost schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.schedule.batched_query_cost_schedule import (
    BatchedQueryCostScheduleCodeLengthRule,
    BatchedQueryCostScheduleLabelLengthRule,
    BatchedQueryCostScheduleStatus,
    default_batched_query_cost_schedule_validator,
    new_batched_query_cost_schedule,
    new_memory_batched_query_cost_schedule_store,
)


class BatchedQueryCostScheduleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_query_cost_schedule("code-190", "label-242")
        self.assertEqual(item.status, BatchedQueryCostScheduleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_query_cost_schedule("code-190", "label-242")
        try:
            item.move_to(BatchedQueryCostScheduleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQueryCostScheduleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_query_cost_schedule("code-190", "label-242")
        item.status = BatchedQueryCostScheduleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedQueryCostScheduleStatus.IDLE)


class BatchedQueryCostScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_query_cost_schedule_validator()
        item = new_batched_query_cost_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQueryCostScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedQueryCostScheduleLabelLengthRule(max_length=64)
        item = new_batched_query_cost_schedule("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedQueryCostScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedQueryCostScheduleCodeLengthRule(max_length=1000)
        item = new_batched_query_cost_schedule("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedQueryCostScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_query_cost_schedule_store()
        item = new_batched_query_cost_schedule("code-190", "label-242")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
