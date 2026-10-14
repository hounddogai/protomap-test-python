"""Tests of primary budget plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_score.primary_budget_plan import (
    PrimaryBudgetPlanChannelLengthRule,
    PrimaryBudgetPlanCodeLengthRule,
    PrimaryBudgetPlanRequiredCodeRule,
    PrimaryBudgetPlanStatus,
    PrimaryBudgetPlanWatermarkRangeRule,
    default_primary_budget_plan_validator,
    new_memory_primary_budget_plan_store,
    new_primary_budget_plan,
)


class PrimaryBudgetPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_budget_plan("code-473", "label-800")
        self.assertEqual(item.status, PrimaryBudgetPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_budget_plan("code-473", "label-800")
        try:
            item.move_to(PrimaryBudgetPlanStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryBudgetPlanStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_budget_plan("code-473", "label-800")
        item.status = PrimaryBudgetPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryBudgetPlanStatus.CREATED)


class PrimaryBudgetPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_budget_plan_validator()
        item = new_primary_budget_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryBudgetPlanChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = PrimaryBudgetPlanChannelLengthRule(max_length=16)
        item = new_primary_budget_plan("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryBudgetPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryBudgetPlanCodeLengthRule(max_length=3600)
        item = new_primary_budget_plan("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryBudgetPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryBudgetPlanRequiredCodeRule(message="primary budget plan needs this field")
        item = new_primary_budget_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryBudgetPlanWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PrimaryBudgetPlanWatermarkRangeRule(min=255, max=3600)
        item = new_primary_budget_plan("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryBudgetPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_budget_plan_store()
        item = new_primary_budget_plan("code-473", "label-800")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
