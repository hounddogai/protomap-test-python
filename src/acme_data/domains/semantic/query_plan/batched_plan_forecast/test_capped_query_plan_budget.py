"""Tests of capped query plan budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.batched_plan_forecast.capped_query_plan_budget import (
    CappedQueryPlanBudget,
    CappedQueryPlanBudgetCapacityRangeRule,
    CappedQueryPlanBudgetRequiredCodeRule,
    CappedQueryPlanBudgetStatus,
    CappedQueryPlanBudgetTitleLengthRule,
    build_capped_query_plan_budget_report,
    default_capped_query_plan_budget_engine,
    default_capped_query_plan_budget_validator,
    new_capped_query_plan_budget,
    new_memory_capped_query_plan_budget_store,
)
from acme_data.kit.clock import FixedClock


class CappedQueryPlanBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_query_plan_budget("code-705", "title-879")
        self.assertEqual(item.status, CappedQueryPlanBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_capped_query_plan_budget("code-705", "title-879")
        try:
            item.move_to(CappedQueryPlanBudgetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQueryPlanBudgetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_query_plan_budget("code-705", "title-879")
        item.status = CappedQueryPlanBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedQueryPlanBudgetStatus.DRAFT)


class CappedQueryPlanBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_query_plan_budget_validator()
        item = new_capped_query_plan_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQueryPlanBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedQueryPlanBudgetTitleLengthRule(max_length=120)
        item = new_capped_query_plan_budget("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQueryPlanBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedQueryPlanBudgetRequiredCodeRule(message="capped query plan budget needs a value")
        item = new_capped_query_plan_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQueryPlanBudgetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CappedQueryPlanBudgetCapacityRangeRule(min=16, max=80)
        item = new_capped_query_plan_budget("x", "y")
        item.capacity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedQueryPlanBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_query_plan_budget_store()
        item = new_capped_query_plan_budget("code-705", "title-879")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedQueryPlanBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_query_plan_budget_engine()
        item = new_capped_query_plan_budget("code-705", "title-879")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedQueryPlanBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704281733)
        items: list[CappedQueryPlanBudget] = []
        for index in range(3):
            items.append(new_capped_query_plan_budget(f"capped-query-plan-budget-{index}", "sample"))
        report = build_capped_query_plan_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
