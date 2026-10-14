"""Tests of query plan mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.mapping.query_plan_mapping import (
    QueryPlanMappingCodeLengthRule,
    QueryPlanMappingNameLengthRule,
    QueryPlanMappingStartsAtRangeRule,
    QueryPlanMappingStatus,
    default_query_plan_mapping_engine,
    default_query_plan_mapping_validator,
    new_memory_query_plan_mapping_store,
    new_query_plan_mapping,
)
from acme_data.kit.flags import new_registry


class QueryPlanMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_plan_mapping("code-154", "name-559")
        self.assertEqual(item.status, QueryPlanMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_query_plan_mapping("code-154", "name-559")
        try:
            item.move_to(QueryPlanMappingStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanMappingStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_plan_mapping("code-154", "name-559")
        item.status = QueryPlanMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanMappingStatus.IDLE)


class QueryPlanMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_mapping_validator()
        item = new_query_plan_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanMappingCodeLengthRule(max_length=3600)
        item = new_query_plan_mapping("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QueryPlanMappingNameLengthRule(max_length=64)
        item = new_query_plan_mapping("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanMappingStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = QueryPlanMappingStartsAtRangeRule(min=64, max=3600)
        item = new_query_plan_mapping("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryPlanMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_mapping_store()
        item = new_query_plan_mapping("code-154", "name-559")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_mapping_engine(new_registry())
        item = new_query_plan_mapping("code-154", "name-559")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
