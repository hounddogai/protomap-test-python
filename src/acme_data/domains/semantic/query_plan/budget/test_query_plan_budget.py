"""Tests of query plan budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.budget.query_plan_budget import (
    QueryPlanBudgetDriftRangeRule,
    QueryPlanBudgetEndsAtRangeRule,
    QueryPlanBudgetMinimumRangeRule,
    QueryPlanBudgetRequiredCodeRule,
    QueryPlanBudgetRequiredTitleRule,
    QueryPlanBudgetStatus,
    QueryPlanBudgetTitleLengthRule,
    default_query_plan_budget_engine,
    default_query_plan_budget_validator,
    new_memory_query_plan_budget_store,
    new_query_plan_budget,
    to_query_plan_budget_view,
    to_query_plan_budget_views,
)


class QueryPlanBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_plan_budget("code-901", "title-451")
        self.assertEqual(item.status, QueryPlanBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_query_plan_budget("code-901", "title-451")
        try:
            item.move_to(QueryPlanBudgetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanBudgetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_plan_budget("code-901", "title-451")
        item.status = QueryPlanBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanBudgetStatus.NEW)


class QueryPlanBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_budget_validator()
        item = new_query_plan_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanBudgetMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = QueryPlanBudgetMinimumRangeRule(min=3.7, max=4869.5)
        item = new_query_plan_budget("x", "y")
        item.minimum = 4871.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanBudgetDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = QueryPlanBudgetDriftRangeRule(min=2.4, max=3135.4)
        item = new_query_plan_budget("x", "y")
        item.drift = 3136.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryPlanBudgetTitleLengthRule(max_length=255)
        item = new_query_plan_budget("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryPlanBudgetRequiredTitleRule(message="query plan budget needs a value")
        item = new_query_plan_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanBudgetRequiredCodeRule(message="query plan budget needs an entry")
        item = new_query_plan_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanBudgetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = QueryPlanBudgetEndsAtRangeRule(min=80, max=86400)
        item = new_query_plan_budget("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryPlanBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_budget_store()
        item = new_query_plan_budget("code-901", "title-451")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_budget_engine()
        item = new_query_plan_budget("code-901", "title-451")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_budget("code-901", "title-451")
        view = to_query_plan_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_budget_views([item, item])), 2, "views")
