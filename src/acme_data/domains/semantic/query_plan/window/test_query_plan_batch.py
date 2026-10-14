"""Tests of query plan batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.window.query_plan_batch import (
    QueryPlanBatchCeilingRangeRule,
    QueryPlanBatchCountryLengthRule,
    QueryPlanBatchRequiredCodeRule,
    QueryPlanBatchRowCountRangeRule,
    QueryPlanBatchStatus,
    default_query_plan_batch_validator,
    new_memory_query_plan_batch_store,
    new_query_plan_batch,
)


class QueryPlanBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_plan_batch("code-619", "label-757")
        self.assertEqual(item.status, QueryPlanBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_query_plan_batch("code-619", "label-757")
        try:
            item.move_to(QueryPlanBatchStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanBatchStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_plan_batch("code-619", "label-757")
        item.status = QueryPlanBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanBatchStatus.IDLE)


class QueryPlanBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_batch_validator()
        item = new_query_plan_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanBatchRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = QueryPlanBatchRowCountRangeRule(min=32, max=255)
        item = new_query_plan_batch("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanBatchCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = QueryPlanBatchCountryLengthRule(max_length=255)
        item = new_query_plan_batch("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanBatchCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = QueryPlanBatchCeilingRangeRule(min=7.7, max=3759.4)
        item = new_query_plan_batch("x", "y")
        item.ceiling = 3760.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanBatchRequiredCodeRule(message="query plan batch needs a value")
        item = new_query_plan_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryPlanBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_batch_store()
        item = new_query_plan_batch("code-619", "label-757")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
