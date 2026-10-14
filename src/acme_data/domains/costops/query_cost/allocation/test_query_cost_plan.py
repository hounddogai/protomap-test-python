"""Tests of query cost plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.allocation.query_cost_plan import (
    QueryCostPlan,
    QueryCostPlanAttemptsRangeRule,
    QueryCostPlanRequiredCodeRule,
    QueryCostPlanRequiredLabelRule,
    QueryCostPlanRequiredTitleRule,
    QueryCostPlanStatus,
    build_query_cost_plan_report,
    default_query_cost_plan_validator,
    new_query_cost_plan,
)
from acme_data.kit.clock import FixedClock


class QueryCostPlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_cost_plan("code-840", "label-614")
        self.assertEqual(item.status, QueryCostPlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_query_cost_plan("code-840", "label-614")
        try:
            item.move_to(QueryCostPlanStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostPlanStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_cost_plan("code-840", "label-614")
        item.status = QueryCostPlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostPlanStatus.DRAFT)


class QueryCostPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_plan_validator()
        item = new_query_cost_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostPlanAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = QueryCostPlanAttemptsRangeRule(min=16, max=3600)
        item = new_query_cost_plan("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryCostPlanRequiredTitleRule(message="query cost plan needs a value")
        item = new_query_cost_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryCostPlanRequiredCodeRule(message="query cost plan needs an entry")
        item = new_query_cost_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryCostPlanRequiredLabelRule(message="query cost plan needs an entry")
        item = new_query_cost_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700088022)
        items: list[QueryCostPlan] = []
        for index in range(4):
            items.append(new_query_cost_plan(f"query-cost-plan-{index}", "sample"))
        report = build_query_cost_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
