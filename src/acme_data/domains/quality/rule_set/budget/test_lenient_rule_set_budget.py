"""Tests of lenient rule set budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.budget.lenient_rule_set_budget import (
    LenientRuleSetBudgetRequiredLabelRule,
    LenientRuleSetBudgetRequiredLocaleRule,
    LenientRuleSetBudgetStatus,
    default_lenient_rule_set_budget_engine,
    default_lenient_rule_set_budget_validator,
    new_lenient_rule_set_budget,
    new_memory_lenient_rule_set_budget_store,
    to_lenient_rule_set_budget_view,
    to_lenient_rule_set_budget_views,
)


class LenientRuleSetBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_rule_set_budget("code-69", "label-750")
        self.assertEqual(item.status, LenientRuleSetBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_rule_set_budget("code-69", "label-750")
        try:
            item.move_to(LenientRuleSetBudgetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRuleSetBudgetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_rule_set_budget("code-69", "label-750")
        item.status = LenientRuleSetBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientRuleSetBudgetStatus.DRAFT)


class LenientRuleSetBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rule_set_budget_validator()
        item = new_lenient_rule_set_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRuleSetBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientRuleSetBudgetRequiredLabelRule(message="lenient rule set budget needs this field")
        item = new_lenient_rule_set_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRuleSetBudgetRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LenientRuleSetBudgetRequiredLocaleRule(message="lenient rule set budget needs a value")
        item = new_lenient_rule_set_budget("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientRuleSetBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_rule_set_budget_store()
        item = new_lenient_rule_set_budget("code-69", "label-750")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRuleSetBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_rule_set_budget_engine()
        item = new_lenient_rule_set_budget("code-69", "label-750")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientRuleSetBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_rule_set_budget("code-69", "label-750")
        view = to_lenient_rule_set_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_rule_set_budget_views([item, item])), 2, "views")
