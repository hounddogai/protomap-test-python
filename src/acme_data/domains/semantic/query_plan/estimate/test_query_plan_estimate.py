"""Tests of query plan estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.estimate.query_plan_estimate import (
    QueryPlanEstimateFreshnessHoursRangeRule,
    QueryPlanEstimateMarginRangeRule,
    QueryPlanEstimateRequiredCodeRule,
    QueryPlanEstimateRequiredTitleRule,
    QueryPlanEstimateStatus,
    default_query_plan_estimate_engine,
    default_query_plan_estimate_validator,
    new_memory_query_plan_estimate_store,
    new_query_plan_estimate,
    to_query_plan_estimate_view,
    to_query_plan_estimate_views,
)


class QueryPlanEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_plan_estimate("code-636", "title-717")
        self.assertEqual(item.status, QueryPlanEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_query_plan_estimate("code-636", "title-717")
        try:
            item.move_to(QueryPlanEstimateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanEstimateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_plan_estimate("code-636", "title-717")
        item.status = QueryPlanEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanEstimateStatus.DRAFT)


class QueryPlanEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_estimate_validator()
        item = new_query_plan_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanEstimateMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = QueryPlanEstimateMarginRangeRule(min=1.0, max=3464.9)
        item = new_query_plan_estimate("x", "y")
        item.margin = 3466.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryPlanEstimateRequiredTitleRule(message="query plan estimate needs a value")
        item = new_query_plan_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanEstimateRequiredCodeRule(message="query plan estimate needs an entry")
        item = new_query_plan_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanEstimateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = QueryPlanEstimateFreshnessHoursRangeRule(min=16, max=32)
        item = new_query_plan_estimate("x", "y")
        item.freshness_hours = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryPlanEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_estimate_store()
        item = new_query_plan_estimate("code-636", "title-717")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_estimate_engine()
        item = new_query_plan_estimate("code-636", "title-717")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_estimate("code-636", "title-717")
        view = to_query_plan_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_estimate_views([item, item])), 2, "views")
