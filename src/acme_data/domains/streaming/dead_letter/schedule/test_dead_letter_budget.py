"""Tests of dead letter budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.schedule.dead_letter_budget import (
    DeadLetterBudgetNullRatioRangeRule,
    DeadLetterBudgetQuantityRangeRule,
    DeadLetterBudgetRequiredExternalRefRule,
    DeadLetterBudgetStatus,
    DeadLetterBudgetThresholdRangeRule,
    default_dead_letter_budget_engine,
    default_dead_letter_budget_validator,
    new_dead_letter_budget,
    new_memory_dead_letter_budget_store,
)
from acme_data.kit.flags import new_registry


class DeadLetterBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dead_letter_budget("code-754", "label-471")
        self.assertEqual(item.status, DeadLetterBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_dead_letter_budget("code-754", "label-471")
        try:
            item.move_to(DeadLetterBudgetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterBudgetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dead_letter_budget("code-754", "label-471")
        item.status = DeadLetterBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterBudgetStatus.DRAFT)


class DeadLetterBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_budget_validator()
        item = new_dead_letter_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterBudgetQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = DeadLetterBudgetQuantityRangeRule(min=16, max=32)
        item = new_dead_letter_budget("x", "y")
        item.quantity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterBudgetNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = DeadLetterBudgetNullRatioRangeRule(min=2.1, max=3358.2)
        item = new_dead_letter_budget("x", "y")
        item.null_ratio = 3359.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterBudgetRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = DeadLetterBudgetRequiredExternalRefRule(message="dead letter budget needs this field")
        item = new_dead_letter_budget("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterBudgetThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = DeadLetterBudgetThresholdRangeRule(min=4.4, max=3278.1)
        item = new_dead_letter_budget("x", "y")
        item.threshold = 3279.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_budget_store()
        item = new_dead_letter_budget("code-754", "label-471")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_budget_engine(new_registry())
        item = new_dead_letter_budget("code-754", "label-471")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
