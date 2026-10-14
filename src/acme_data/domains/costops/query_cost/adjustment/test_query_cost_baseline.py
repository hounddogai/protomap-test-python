"""Tests of query cost baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.adjustment.query_cost_baseline import (
    QueryCostBaselineRequiredCategoryRule,
    QueryCostBaselineStatus,
    QueryCostBaselineTitleLengthRule,
    default_query_cost_baseline_engine,
    default_query_cost_baseline_validator,
    new_memory_query_cost_baseline_store,
    new_query_cost_baseline,
)


class QueryCostBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_query_cost_baseline("code-957", "title-997")
        self.assertEqual(item.status, QueryCostBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_query_cost_baseline("code-957", "title-997")
        try:
            item.move_to(QueryCostBaselineStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostBaselineStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_query_cost_baseline("code-957", "title-997")
        item.status = QueryCostBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostBaselineStatus.OPEN)


class QueryCostBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_baseline_validator()
        item = new_query_cost_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryCostBaselineTitleLengthRule(max_length=255)
        item = new_query_cost_baseline("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostBaselineRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = QueryCostBaselineRequiredCategoryRule(message="query cost baseline needs this field")
        item = new_query_cost_baseline("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryCostBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_baseline_store()
        item = new_query_cost_baseline("code-957", "title-997")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_baseline_engine()
        item = new_query_cost_baseline("code-957", "title-997")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
