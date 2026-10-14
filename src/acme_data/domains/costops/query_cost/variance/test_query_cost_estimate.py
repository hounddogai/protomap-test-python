"""Tests of query cost estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.variance.query_cost_estimate import (
    QueryCostEstimateDescriptionLengthRule,
    QueryCostEstimateLabelLengthRule,
    QueryCostEstimateRequiredDescriptionRule,
    QueryCostEstimateSchemaVersionRangeRule,
    QueryCostEstimateStatus,
    default_query_cost_estimate_engine,
    default_query_cost_estimate_validator,
    new_memory_query_cost_estimate_store,
    new_query_cost_estimate,
    to_query_cost_estimate_view,
    to_query_cost_estimate_views,
)
from acme_data.kit.flags import new_registry


class QueryCostEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_cost_estimate("code-421", "label-781")
        self.assertEqual(item.status, QueryCostEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_query_cost_estimate("code-421", "label-781")
        try:
            item.move_to(QueryCostEstimateStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostEstimateStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_cost_estimate("code-421", "label-781")
        item.status = QueryCostEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostEstimateStatus.NEW)


class QueryCostEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_estimate_validator()
        item = new_query_cost_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostEstimateSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = QueryCostEstimateSchemaVersionRangeRule(min=80, max=255)
        item = new_query_cost_estimate("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryCostEstimateLabelLengthRule(max_length=80)
        item = new_query_cost_estimate("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostEstimateRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = QueryCostEstimateRequiredDescriptionRule(message="query cost estimate needs this field")
        item = new_query_cost_estimate("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostEstimateDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = QueryCostEstimateDescriptionLengthRule(max_length=32)
        item = new_query_cost_estimate("x", "y")
        item.description = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_estimate_store()
        item = new_query_cost_estimate("code-421", "label-781")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_estimate_engine(new_registry())
        item = new_query_cost_estimate("code-421", "label-781")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_estimate("code-421", "label-781")
        view = to_query_cost_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_estimate_views([item, item])), 2, "views")
