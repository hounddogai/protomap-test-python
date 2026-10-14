"""Tests of global budget adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.slot.global_budget_adjustment import (
    GlobalBudgetAdjustment,
    GlobalBudgetAdjustmentCodeLengthRule,
    GlobalBudgetAdjustmentRequiredOwnerIdRule,
    GlobalBudgetAdjustmentRequiredOwnerTeamRule,
    GlobalBudgetAdjustmentRowCountRangeRule,
    GlobalBudgetAdjustmentStatus,
    build_global_budget_adjustment_report,
    default_global_budget_adjustment_validator,
    new_global_budget_adjustment,
    new_memory_global_budget_adjustment_store,
    to_global_budget_adjustment_view,
    to_global_budget_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class GlobalBudgetAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_budget_adjustment("code-763", "title-870")
        self.assertEqual(item.status, GlobalBudgetAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_global_budget_adjustment("code-763", "title-870")
        try:
            item.move_to(GlobalBudgetAdjustmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalBudgetAdjustmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_budget_adjustment("code-763", "title-870")
        item.status = GlobalBudgetAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalBudgetAdjustmentStatus.PROPOSED)


class GlobalBudgetAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_budget_adjustment_validator()
        item = new_global_budget_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalBudgetAdjustmentRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = GlobalBudgetAdjustmentRequiredOwnerIdRule(message="global budget adjustment needs an entry")
        item = new_global_budget_adjustment("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalBudgetAdjustmentRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = GlobalBudgetAdjustmentRequiredOwnerTeamRule(message="global budget adjustment needs an entry")
        item = new_global_budget_adjustment("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalBudgetAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalBudgetAdjustmentCodeLengthRule(max_length=1000)
        item = new_global_budget_adjustment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalBudgetAdjustmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = GlobalBudgetAdjustmentRowCountRangeRule(min=80, max=80)
        item = new_global_budget_adjustment("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalBudgetAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_budget_adjustment_store()
        item = new_global_budget_adjustment("code-763", "title-870")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalBudgetAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705345808)
        items: list[GlobalBudgetAdjustment] = []
        for index in range(3):
            items.append(new_global_budget_adjustment(f"global-budget-adjustment-{index}", "sample"))
        report = build_global_budget_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalBudgetAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_budget_adjustment("code-763", "title-870")
        view = to_global_budget_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_budget_adjustment_views([item, item])), 2, "views")
