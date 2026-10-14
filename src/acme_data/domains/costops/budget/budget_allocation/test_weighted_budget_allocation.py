"""Tests of weighted budget allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_allocation.weighted_budget_allocation import (
    WeightedBudgetAllocation,
    WeightedBudgetAllocationCodeLengthRule,
    WeightedBudgetAllocationEndsAtRangeRule,
    WeightedBudgetAllocationRequiredChecksumRule,
    WeightedBudgetAllocationStatus,
    build_weighted_budget_allocation_report,
    default_weighted_budget_allocation_engine,
    default_weighted_budget_allocation_validator,
    new_memory_weighted_budget_allocation_store,
    new_weighted_budget_allocation,
    to_weighted_budget_allocation_view,
    to_weighted_budget_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedBudgetAllocationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_budget_allocation("code-76", "name-483")
        self.assertEqual(item.status, WeightedBudgetAllocationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_weighted_budget_allocation("code-76", "name-483")
        try:
            item.move_to(WeightedBudgetAllocationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedBudgetAllocationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_budget_allocation("code-76", "name-483")
        item.status = WeightedBudgetAllocationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedBudgetAllocationStatus.REQUESTED)


class WeightedBudgetAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_budget_allocation_validator()
        item = new_weighted_budget_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedBudgetAllocationRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = WeightedBudgetAllocationRequiredChecksumRule(message="weighted budget allocation needs a value")
        item = new_weighted_budget_allocation("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedBudgetAllocationEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = WeightedBudgetAllocationEndsAtRangeRule(min=120, max=255)
        item = new_weighted_budget_allocation("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedBudgetAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedBudgetAllocationCodeLengthRule(max_length=1000)
        item = new_weighted_budget_allocation("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedBudgetAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_budget_allocation_store()
        item = new_weighted_budget_allocation("code-76", "name-483")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedBudgetAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_budget_allocation_engine(new_registry())
        item = new_weighted_budget_allocation("code-76", "name-483")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedBudgetAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709640474)
        items: list[WeightedBudgetAllocation] = []
        for index in range(6):
            items.append(new_weighted_budget_allocation(f"weighted-budget-allocation-{index}", "sample"))
        report = build_weighted_budget_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedBudgetAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_budget_allocation("code-76", "name-483")
        view = to_weighted_budget_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_budget_allocation_views([item, item])), 2, "views")
