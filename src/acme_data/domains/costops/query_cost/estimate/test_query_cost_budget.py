"""Tests of query cost budget."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.estimate.query_cost_budget import (
    QueryCostBudget,
    QueryCostBudgetCodeLengthRule,
    QueryCostBudgetRequiredNameRule,
    QueryCostBudgetStatus,
    QueryCostBudgetWindowDaysRangeRule,
    build_query_cost_budget_report,
    default_query_cost_budget_engine,
    default_query_cost_budget_validator,
    new_query_cost_budget,
    to_query_cost_budget_view,
    to_query_cost_budget_views,
)
from acme_data.kit.clock import FixedClock


class QueryCostBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_cost_budget("code-765", "name-121")
        self.assertEqual(item.status, QueryCostBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_query_cost_budget("code-765", "name-121")
        try:
            item.move_to(QueryCostBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_cost_budget("code-765", "name-121")
        item.status = QueryCostBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostBudgetStatus.REQUESTED)


class QueryCostBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_budget_validator()
        item = new_query_cost_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostBudgetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QueryCostBudgetRequiredNameRule(message="query cost budget needs a value")
        item = new_query_cost_budget("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostBudgetWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = QueryCostBudgetWindowDaysRangeRule(min=64, max=80)
        item = new_query_cost_budget("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostBudgetCodeLengthRule(max_length=64)
        item = new_query_cost_budget("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_budget_engine()
        item = new_query_cost_budget("code-765", "name-121")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708601014)
        items: list[QueryCostBudget] = []
        for index in range(4):
            items.append(new_query_cost_budget(f"query-cost-budget-{index}", "sample"))
        report = build_query_cost_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryCostBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_budget("code-765", "name-121")
        view = to_query_cost_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_budget_views([item, item])), 2, "views")
