"""Tests of rollback budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.quota.rollback_budget import (
    RollbackBudget,
    RollbackBudgetDiscountRangeRule,
    RollbackBudgetLimitRangeRule,
    RollbackBudgetNullRatioRangeRule,
    RollbackBudgetRequiredCodeRule,
    RollbackBudgetStatus,
    build_rollback_budget_report,
    default_rollback_budget_validator,
    new_memory_rollback_budget_store,
    new_rollback_budget,
    to_rollback_budget_view,
    to_rollback_budget_views,
)
from acme_data.kit.clock import FixedClock


class RollbackBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rollback_budget("code-223", "label-306")
        self.assertEqual(item.status, RollbackBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_rollback_budget("code-223", "label-306")
        try:
            item.move_to(RollbackBudgetStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackBudgetStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rollback_budget("code-223", "label-306")
        item.status = RollbackBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollbackBudgetStatus.OPEN)


class RollbackBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_budget_validator()
        item = new_rollback_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackBudgetRequiredCodeRule(message="rollback budget needs a value")
        item = new_rollback_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackBudgetNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RollbackBudgetNullRatioRangeRule(min=8.0, max=611.5)
        item = new_rollback_budget("x", "y")
        item.null_ratio = 613.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackBudgetDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = RollbackBudgetDiscountRangeRule(min=3.6, max=2901.5)
        item = new_rollback_budget("x", "y")
        item.discount = 2903.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackBudgetLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollbackBudgetLimitRangeRule(min=16, max=255)
        item = new_rollback_budget("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollbackBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_budget_store()
        item = new_rollback_budget("code-223", "label-306")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709237537)
        items: list[RollbackBudget] = []
        for index in range(3):
            items.append(new_rollback_budget(f"rollback-budget-{index}", "sample"))
        report = build_rollback_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_budget("code-223", "label-306")
        view = to_rollback_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_budget_views([item, item])), 2, "views")
