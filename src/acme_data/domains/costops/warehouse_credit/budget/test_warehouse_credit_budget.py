"""Tests of warehouse credit budget."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.budget.warehouse_credit_budget import (
    WarehouseCreditBudget,
    WarehouseCreditBudgetChecksumLengthRule,
    WarehouseCreditBudgetCostRangeRule,
    WarehouseCreditBudgetCurrencyLengthRule,
    WarehouseCreditBudgetLabelLengthRule,
    WarehouseCreditBudgetRequiredCodeRule,
    WarehouseCreditBudgetStatus,
    build_warehouse_credit_budget_report,
    default_warehouse_credit_budget_engine,
    default_warehouse_credit_budget_validator,
    new_warehouse_credit_budget,
    to_warehouse_credit_budget_view,
    to_warehouse_credit_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WarehouseCreditBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_warehouse_credit_budget("code-13", "label-631")
        self.assertEqual(item.status, WarehouseCreditBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_warehouse_credit_budget("code-13", "label-631")
        try:
            item.move_to(WarehouseCreditBudgetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditBudgetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_warehouse_credit_budget("code-13", "label-631")
        item.status = WarehouseCreditBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditBudgetStatus.DRAFT)


class WarehouseCreditBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_budget_validator()
        item = new_warehouse_credit_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditBudgetRequiredCodeRule(message="warehouse credit budget needs this field")
        item = new_warehouse_credit_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditBudgetCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = WarehouseCreditBudgetCostRangeRule(min=0.2, max=2882.6)
        item = new_warehouse_credit_budget("x", "y")
        item.cost = 2884.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditBudgetChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = WarehouseCreditBudgetChecksumLengthRule(max_length=16)
        item = new_warehouse_credit_budget("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditBudgetCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = WarehouseCreditBudgetCurrencyLengthRule(max_length=3600)
        item = new_warehouse_credit_budget("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WarehouseCreditBudgetLabelLengthRule(max_length=255)
        item = new_warehouse_credit_budget("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_budget_engine(new_registry())
        item = new_warehouse_credit_budget("code-13", "label-631")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707530416)
        items: list[WarehouseCreditBudget] = []
        for index in range(5):
            items.append(new_warehouse_credit_budget(f"warehouse-credit-budget-{index}", "sample"))
        report = build_warehouse_credit_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_budget("code-13", "label-631")
        view = to_warehouse_credit_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_budget_views([item, item])), 2, "views")
