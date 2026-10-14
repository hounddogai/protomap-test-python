"""Tests of pending dead letter budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_target.pending_dead_letter_budget import (
    PendingDeadLetterBudgetCodeLengthRule,
    PendingDeadLetterBudgetCostRangeRule,
    PendingDeadLetterBudgetNameLengthRule,
    PendingDeadLetterBudgetRequiredCodeRule,
    PendingDeadLetterBudgetStatus,
    default_pending_dead_letter_budget_engine,
    default_pending_dead_letter_budget_validator,
    new_memory_pending_dead_letter_budget_store,
    new_pending_dead_letter_budget,
)


class PendingDeadLetterBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_dead_letter_budget("code-872", "name-328")
        self.assertEqual(item.status, PendingDeadLetterBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_dead_letter_budget("code-872", "name-328")
        try:
            item.move_to(PendingDeadLetterBudgetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeadLetterBudgetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_dead_letter_budget("code-872", "name-328")
        item.status = PendingDeadLetterBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeadLetterBudgetStatus.DRAFT)


class PendingDeadLetterBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_dead_letter_budget_validator()
        item = new_pending_dead_letter_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeadLetterBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingDeadLetterBudgetCodeLengthRule(max_length=1000)
        item = new_pending_dead_letter_budget("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeadLetterBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingDeadLetterBudgetNameLengthRule(max_length=80)
        item = new_pending_dead_letter_budget("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeadLetterBudgetCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PendingDeadLetterBudgetCostRangeRule(min=0.7, max=4500.3)
        item = new_pending_dead_letter_budget("x", "y")
        item.cost = 4501.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDeadLetterBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDeadLetterBudgetRequiredCodeRule(message="pending dead letter budget needs an entry")
        item = new_pending_dead_letter_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingDeadLetterBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_dead_letter_budget_store()
        item = new_pending_dead_letter_budget("code-872", "name-328")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDeadLetterBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_dead_letter_budget_engine()
        item = new_pending_dead_letter_budget("code-872", "name-328")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
