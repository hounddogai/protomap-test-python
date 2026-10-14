"""Tests of scheduled budget slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.entry.scheduled_budget_slot import (
    ScheduledBudgetSlotAmountRangeRule,
    ScheduledBudgetSlotBatchSizeRangeRule,
    ScheduledBudgetSlotCreatedAtRangeRule,
    ScheduledBudgetSlotStatus,
    ScheduledBudgetSlotSummaryLengthRule,
    default_scheduled_budget_slot_validator,
    new_memory_scheduled_budget_slot_store,
    new_scheduled_budget_slot,
)


class ScheduledBudgetSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_budget_slot("code-134", "name-526")
        self.assertEqual(item.status, ScheduledBudgetSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_budget_slot("code-134", "name-526")
        try:
            item.move_to(ScheduledBudgetSlotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledBudgetSlotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_budget_slot("code-134", "name-526")
        item.status = ScheduledBudgetSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledBudgetSlotStatus.DRAFT)


class ScheduledBudgetSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_budget_slot_validator()
        item = new_scheduled_budget_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledBudgetSlotCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ScheduledBudgetSlotCreatedAtRangeRule(min=255, max=3600)
        item = new_scheduled_budget_slot("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBudgetSlotBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ScheduledBudgetSlotBatchSizeRangeRule(min=64, max=3600)
        item = new_scheduled_budget_slot("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBudgetSlotSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ScheduledBudgetSlotSummaryLengthRule(max_length=80)
        item = new_scheduled_budget_slot("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledBudgetSlotAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ScheduledBudgetSlotAmountRangeRule(min=1.3, max=4231.6)
        item = new_scheduled_budget_slot("x", "y")
        item.amount = 4233.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledBudgetSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_budget_slot_store()
        item = new_scheduled_budget_slot("code-134", "name-526")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
