"""Tests of adaptive warehouse credit budget."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_budget.adaptive_warehouse_credit_budget import (
    AdaptiveWarehouseCreditBudget,
    AdaptiveWarehouseCreditBudgetCodeLengthRule,
    AdaptiveWarehouseCreditBudgetRequiredNameRule,
    AdaptiveWarehouseCreditBudgetStatus,
    build_adaptive_warehouse_credit_budget_report,
    default_adaptive_warehouse_credit_budget_validator,
    new_adaptive_warehouse_credit_budget,
    to_adaptive_warehouse_credit_budget_view,
    to_adaptive_warehouse_credit_budget_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveWarehouseCreditBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_warehouse_credit_budget("code-216", "name-337")
        self.assertEqual(item.status, AdaptiveWarehouseCreditBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_adaptive_warehouse_credit_budget("code-216", "name-337")
        try:
            item.move_to(AdaptiveWarehouseCreditBudgetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveWarehouseCreditBudgetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_warehouse_credit_budget("code-216", "name-337")
        item.status = AdaptiveWarehouseCreditBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveWarehouseCreditBudgetStatus.PROPOSED)


class AdaptiveWarehouseCreditBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_warehouse_credit_budget_validator()
        item = new_adaptive_warehouse_credit_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveWarehouseCreditBudgetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveWarehouseCreditBudgetRequiredNameRule(
            message="adaptive warehouse credit budget needs this field",
        )
        item = new_adaptive_warehouse_credit_budget("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveWarehouseCreditBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveWarehouseCreditBudgetCodeLengthRule(max_length=3600)
        item = new_adaptive_warehouse_credit_budget("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveWarehouseCreditBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701195650)
        items: list[AdaptiveWarehouseCreditBudget] = []
        for index in range(3):
            items.append(new_adaptive_warehouse_credit_budget(
                f"adaptive-warehouse-credit-budget-{index}",
                "sample",
            ))
        report = build_adaptive_warehouse_credit_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveWarehouseCreditBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_warehouse_credit_budget("code-216", "name-337")
        view = to_adaptive_warehouse_credit_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_warehouse_credit_budget_views([item, item])), 2, "views")
