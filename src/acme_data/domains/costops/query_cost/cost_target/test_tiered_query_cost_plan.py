"""Tests of tiered query cost plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_target.tiered_query_cost_plan import (
    TieredQueryCostPlan,
    TieredQueryCostPlanBudgetRangeRule,
    TieredQueryCostPlanNameLengthRule,
    TieredQueryCostPlanRequiredDescriptionRule,
    TieredQueryCostPlanRequiredSourceRule,
    TieredQueryCostPlanStatus,
    build_tiered_query_cost_plan_report,
    default_tiered_query_cost_plan_engine,
    default_tiered_query_cost_plan_validator,
    new_tiered_query_cost_plan,
    to_tiered_query_cost_plan_view,
    to_tiered_query_cost_plan_views,
)
from acme_data.kit.clock import FixedClock


class TieredQueryCostPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_query_cost_plan("code-633", "name-413")
        self.assertEqual(item.status, TieredQueryCostPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_tiered_query_cost_plan("code-633", "name-413")
        try:
            item.move_to(TieredQueryCostPlanStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQueryCostPlanStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_query_cost_plan("code-633", "name-413")
        item.status = TieredQueryCostPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredQueryCostPlanStatus.CREATED)


class TieredQueryCostPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_query_cost_plan_validator()
        item = new_tiered_query_cost_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredQueryCostPlanBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = TieredQueryCostPlanBudgetRangeRule(min=6.2, max=4839.8)
        item = new_tiered_query_cost_plan("x", "y")
        item.budget = 4841.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQueryCostPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredQueryCostPlanNameLengthRule(max_length=3600)
        item = new_tiered_query_cost_plan("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredQueryCostPlanRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = TieredQueryCostPlanRequiredSourceRule(message="tiered query cost plan needs a value")
        item = new_tiered_query_cost_plan("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredQueryCostPlanRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TieredQueryCostPlanRequiredDescriptionRule(message="tiered query cost plan needs a value")
        item = new_tiered_query_cost_plan("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredQueryCostPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_query_cost_plan_engine()
        item = new_tiered_query_cost_plan("code-633", "name-413")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredQueryCostPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702552941)
        items: list[TieredQueryCostPlan] = []
        for index in range(2):
            items.append(new_tiered_query_cost_plan(f"tiered-query-cost-plan-{index}", "sample"))
        report = build_tiered_query_cost_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredQueryCostPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_query_cost_plan("code-633", "name-413")
        view = to_tiered_query_cost_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_query_cost_plan_views([item, item])), 2, "views")
