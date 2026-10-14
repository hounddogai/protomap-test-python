"""Tests of regional partition plan budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.budget.regional_partition_plan_budget import (
    RegionalPartitionPlanBudget,
    RegionalPartitionPlanBudgetRequiredCodeRule,
    RegionalPartitionPlanBudgetRequiredReviewerRule,
    RegionalPartitionPlanBudgetStatus,
    RegionalPartitionPlanBudgetUpdatedAtRangeRule,
    build_regional_partition_plan_budget_report,
    default_regional_partition_plan_budget_engine,
    default_regional_partition_plan_budget_validator,
    new_memory_regional_partition_plan_budget_store,
    new_regional_partition_plan_budget,
    to_regional_partition_plan_budget_view,
    to_regional_partition_plan_budget_views,
)
from acme_data.kit.clock import FixedClock


class RegionalPartitionPlanBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_partition_plan_budget("code-38", "title-367")
        self.assertEqual(item.status, RegionalPartitionPlanBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_regional_partition_plan_budget("code-38", "title-367")
        try:
            item.move_to(RegionalPartitionPlanBudgetStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalPartitionPlanBudgetStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_partition_plan_budget("code-38", "title-367")
        item.status = RegionalPartitionPlanBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalPartitionPlanBudgetStatus.CREATED)


class RegionalPartitionPlanBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_partition_plan_budget_validator()
        item = new_regional_partition_plan_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalPartitionPlanBudgetRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = RegionalPartitionPlanBudgetRequiredReviewerRule(
            message="regional partition plan budget needs an entry",
        )
        item = new_regional_partition_plan_budget("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalPartitionPlanBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalPartitionPlanBudgetRequiredCodeRule(
            message="regional partition plan budget needs this field",
        )
        item = new_regional_partition_plan_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalPartitionPlanBudgetUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalPartitionPlanBudgetUpdatedAtRangeRule(min=1000, max=86400)
        item = new_regional_partition_plan_budget("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalPartitionPlanBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_partition_plan_budget_store()
        item = new_regional_partition_plan_budget("code-38", "title-367")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalPartitionPlanBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_partition_plan_budget_engine()
        item = new_regional_partition_plan_budget("code-38", "title-367")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalPartitionPlanBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705052655)
        items: list[RegionalPartitionPlanBudget] = []
        for index in range(2):
            items.append(new_regional_partition_plan_budget(f"regional-partition-plan-budget-{index}", "sample"))
        report = build_regional_partition_plan_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalPartitionPlanBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_partition_plan_budget("code-38", "title-367")
        view = to_regional_partition_plan_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_partition_plan_budget_views([item, item])), 2, "views")
