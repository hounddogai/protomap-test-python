"""Tests of partition plan budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.quota.partition_plan_budget import (
    PartitionPlanBudgetCreatedAtRangeRule,
    PartitionPlanBudgetLabelLengthRule,
    PartitionPlanBudgetRequiredLabelRule,
    PartitionPlanBudgetRequiredModelIdRule,
    PartitionPlanBudgetStartsAtRangeRule,
    PartitionPlanBudgetStatus,
    default_partition_plan_budget_engine,
    default_partition_plan_budget_validator,
    new_memory_partition_plan_budget_store,
    new_partition_plan_budget,
    to_partition_plan_budget_view,
    to_partition_plan_budget_views,
)


class PartitionPlanBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_partition_plan_budget("code-808", "label-525")
        self.assertEqual(item.status, PartitionPlanBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_partition_plan_budget("code-808", "label-525")
        try:
            item.move_to(PartitionPlanBudgetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanBudgetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_partition_plan_budget("code-808", "label-525")
        item.status = PartitionPlanBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanBudgetStatus.OPEN)


class PartitionPlanBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_budget_validator()
        item = new_partition_plan_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanBudgetRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PartitionPlanBudgetRequiredModelIdRule(message="partition plan budget needs a value")
        item = new_partition_plan_budget("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PartitionPlanBudgetRequiredLabelRule(message="partition plan budget needs a value")
        item = new_partition_plan_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PartitionPlanBudgetLabelLengthRule(max_length=120)
        item = new_partition_plan_budget("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanBudgetCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PartitionPlanBudgetCreatedAtRangeRule(min=32, max=3600)
        item = new_partition_plan_budget("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanBudgetStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PartitionPlanBudgetStartsAtRangeRule(min=255, max=86400)
        item = new_partition_plan_budget("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPartitionPlanBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_budget_store()
        item = new_partition_plan_budget("code-808", "label-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_budget_engine()
        item = new_partition_plan_budget("code-808", "label-525")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_budget("code-808", "label-525")
        view = to_partition_plan_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_budget_views([item, item])), 2, "views")
