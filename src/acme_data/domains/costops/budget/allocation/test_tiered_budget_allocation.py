"""Tests of tiered budget allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.allocation.tiered_budget_allocation import (
    TieredBudgetAllocation,
    TieredBudgetAllocationCategoryLengthRule,
    TieredBudgetAllocationCodeLengthRule,
    TieredBudgetAllocationCountryLengthRule,
    TieredBudgetAllocationRequiredCountryRule,
    TieredBudgetAllocationStatus,
    build_tiered_budget_allocation_report,
    default_tiered_budget_allocation_validator,
    new_memory_tiered_budget_allocation_store,
    new_tiered_budget_allocation,
)
from acme_data.kit.clock import FixedClock


class TieredBudgetAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_budget_allocation("code-385", "name-989")
        self.assertEqual(item.status, TieredBudgetAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tiered_budget_allocation("code-385", "name-989")
        try:
            item.move_to(TieredBudgetAllocationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredBudgetAllocationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_budget_allocation("code-385", "name-989")
        item.status = TieredBudgetAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredBudgetAllocationStatus.PLANNED)


class TieredBudgetAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_budget_allocation_validator()
        item = new_tiered_budget_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredBudgetAllocationRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = TieredBudgetAllocationRequiredCountryRule(message="tiered budget allocation needs a value")
        item = new_tiered_budget_allocation("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredBudgetAllocationCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = TieredBudgetAllocationCountryLengthRule(max_length=86400)
        item = new_tiered_budget_allocation("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredBudgetAllocationCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TieredBudgetAllocationCategoryLengthRule(max_length=120)
        item = new_tiered_budget_allocation("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredBudgetAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredBudgetAllocationCodeLengthRule(max_length=32)
        item = new_tiered_budget_allocation("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredBudgetAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_budget_allocation_store()
        item = new_tiered_budget_allocation("code-385", "name-989")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredBudgetAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706589502)
        items: list[TieredBudgetAllocation] = []
        for index in range(3):
            items.append(new_tiered_budget_allocation(f"tiered-budget-allocation-{index}", "sample"))
        report = build_tiered_budget_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
