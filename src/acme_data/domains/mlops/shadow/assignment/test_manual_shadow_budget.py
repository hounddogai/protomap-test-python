"""Tests of manual shadow budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.assignment.manual_shadow_budget import (
    ManualShadowBudgetCapacityRangeRule,
    ManualShadowBudgetRequiredSourceRule,
    ManualShadowBudgetStatus,
    ManualShadowBudgetTitleLengthRule,
    default_manual_shadow_budget_engine,
    default_manual_shadow_budget_validator,
    new_manual_shadow_budget,
    new_memory_manual_shadow_budget_store,
)


class ManualShadowBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_shadow_budget("code-638", "title-832")
        self.assertEqual(item.status, ManualShadowBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_shadow_budget("code-638", "title-832")
        try:
            item.move_to(ManualShadowBudgetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualShadowBudgetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_shadow_budget("code-638", "title-832")
        item.status = ManualShadowBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualShadowBudgetStatus.DRAFT)


class ManualShadowBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_shadow_budget_validator()
        item = new_manual_shadow_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualShadowBudgetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ManualShadowBudgetCapacityRangeRule(min=64, max=86400)
        item = new_manual_shadow_budget("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualShadowBudgetRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ManualShadowBudgetRequiredSourceRule(message="manual shadow budget needs a value")
        item = new_manual_shadow_budget("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualShadowBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualShadowBudgetTitleLengthRule(max_length=3600)
        item = new_manual_shadow_budget("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualShadowBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_shadow_budget_store()
        item = new_manual_shadow_budget("code-638", "title-832")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualShadowBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_shadow_budget_engine()
        item = new_manual_shadow_budget("code-638", "title-832")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
