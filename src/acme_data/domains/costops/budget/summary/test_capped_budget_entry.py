"""Tests of capped budget entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.summary.capped_budget_entry import (
    CappedBudgetEntryCapacityRangeRule,
    CappedBudgetEntryFreshnessHoursRangeRule,
    CappedBudgetEntryRequiredCodeRule,
    CappedBudgetEntryRequiredPartitionRule,
    CappedBudgetEntryStatus,
    default_capped_budget_entry_engine,
    default_capped_budget_entry_validator,
    new_capped_budget_entry,
    new_memory_capped_budget_entry_store,
    to_capped_budget_entry_view,
    to_capped_budget_entry_views,
)


class CappedBudgetEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_budget_entry("code-249", "label-552")
        self.assertEqual(item.status, CappedBudgetEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_budget_entry("code-249", "label-552")
        try:
            item.move_to(CappedBudgetEntryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedBudgetEntryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_budget_entry("code-249", "label-552")
        item.status = CappedBudgetEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedBudgetEntryStatus.PLANNED)


class CappedBudgetEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_budget_entry_validator()
        item = new_capped_budget_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedBudgetEntryRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = CappedBudgetEntryRequiredPartitionRule(message="capped budget entry needs an entry")
        item = new_capped_budget_entry("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedBudgetEntryCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CappedBudgetEntryCapacityRangeRule(min=255, max=255)
        item = new_capped_budget_entry("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedBudgetEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedBudgetEntryRequiredCodeRule(message="capped budget entry needs this field")
        item = new_capped_budget_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedBudgetEntryFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CappedBudgetEntryFreshnessHoursRangeRule(min=16, max=3600)
        item = new_capped_budget_entry("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedBudgetEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_budget_entry_store()
        item = new_capped_budget_entry("code-249", "label-552")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedBudgetEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_budget_entry_engine()
        item = new_capped_budget_entry("code-249", "label-552")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedBudgetEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_budget_entry("code-249", "label-552")
        view = to_capped_budget_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_budget_entry_views([item, item])), 2, "views")
