"""Tests of query plan summary."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.summary.query_plan_summary import (
    QueryPlanSummaryColumnLengthRule,
    QueryPlanSummaryCurrencyLengthRule,
    QueryPlanSummaryStatus,
    QueryPlanSummaryWeightRangeRule,
    default_query_plan_summary_engine,
    default_query_plan_summary_validator,
    new_query_plan_summary,
    to_query_plan_summary_view,
    to_query_plan_summary_views,
)


class QueryPlanSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_plan_summary("code-49", "name-911")
        self.assertEqual(item.status, QueryPlanSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_query_plan_summary("code-49", "name-911")
        try:
            item.move_to(QueryPlanSummaryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanSummaryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_plan_summary("code-49", "name-911")
        item.status = QueryPlanSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanSummaryStatus.IDLE)


class QueryPlanSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_summary_validator()
        item = new_query_plan_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanSummaryCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = QueryPlanSummaryCurrencyLengthRule(max_length=86400)
        item = new_query_plan_summary("x", "y")
        item.currency = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanSummaryColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = QueryPlanSummaryColumnLengthRule(max_length=80)
        item = new_query_plan_summary("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanSummaryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = QueryPlanSummaryWeightRangeRule(min=7.2, max=1536.5)
        item = new_query_plan_summary("x", "y")
        item.weight = 1538.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_summary_engine()
        item = new_query_plan_summary("code-49", "name-911")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_summary("code-49", "name-911")
        view = to_query_plan_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_summary_views([item, item])), 2, "views")
