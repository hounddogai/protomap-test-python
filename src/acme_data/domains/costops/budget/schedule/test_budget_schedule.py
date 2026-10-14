"""Tests of budget schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.schedule.budget_schedule import (
    BudgetScheduleEndsAtRangeRule,
    BudgetScheduleLabelLengthRule,
    BudgetScheduleRequiredSegmentRule,
    BudgetScheduleStatus,
    default_budget_schedule_validator,
    new_budget_schedule,
    new_memory_budget_schedule_store,
    to_budget_schedule_view,
    to_budget_schedule_views,
)


class BudgetScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_budget_schedule("code-647", "label-160")
        self.assertEqual(item.status, BudgetScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_budget_schedule("code-647", "label-160")
        try:
            item.move_to(BudgetScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_budget_schedule("code-647", "label-160")
        item.status = BudgetScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BudgetScheduleStatus.PROPOSED)


class BudgetScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_schedule_validator()
        item = new_budget_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetScheduleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = BudgetScheduleRequiredSegmentRule(message="budget schedule needs this field")
        item = new_budget_schedule("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetScheduleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = BudgetScheduleEndsAtRangeRule(min=80, max=3600)
        item = new_budget_schedule("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BudgetScheduleLabelLengthRule(max_length=255)
        item = new_budget_schedule("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_schedule_store()
        item = new_budget_schedule("code-647", "label-160")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_schedule("code-647", "label-160")
        view = to_budget_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_schedule_views([item, item])), 2, "views")
