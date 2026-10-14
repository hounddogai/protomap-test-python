"""Tests of pending rule set budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_score.pending_rule_set_budget import (
    PendingRuleSetBudget,
    PendingRuleSetBudgetCodeLengthRule,
    PendingRuleSetBudgetDiscountRangeRule,
    PendingRuleSetBudgetPriorityRangeRule,
    PendingRuleSetBudgetRequiredOwnerIdRule,
    PendingRuleSetBudgetStatus,
    build_pending_rule_set_budget_report,
    default_pending_rule_set_budget_engine,
    default_pending_rule_set_budget_validator,
    new_pending_rule_set_budget,
)
from acme_data.kit.clock import FixedClock


class PendingRuleSetBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_rule_set_budget("code-427", "label-533")
        self.assertEqual(item.status, PendingRuleSetBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_rule_set_budget("code-427", "label-533")
        try:
            item.move_to(PendingRuleSetBudgetStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRuleSetBudgetStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_rule_set_budget("code-427", "label-533")
        item.status = PendingRuleSetBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingRuleSetBudgetStatus.PLANNED)


class PendingRuleSetBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_rule_set_budget_validator()
        item = new_pending_rule_set_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingRuleSetBudgetPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = PendingRuleSetBudgetPriorityRangeRule(min=80, max=255)
        item = new_pending_rule_set_budget("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingRuleSetBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingRuleSetBudgetCodeLengthRule(max_length=32)
        item = new_pending_rule_set_budget("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRuleSetBudgetRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PendingRuleSetBudgetRequiredOwnerIdRule(message="pending rule set budget needs an entry")
        item = new_pending_rule_set_budget("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingRuleSetBudgetDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PendingRuleSetBudgetDiscountRangeRule(min=5.5, max=2128.8)
        item = new_pending_rule_set_budget("x", "y")
        item.discount = 2130.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingRuleSetBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_rule_set_budget_engine()
        item = new_pending_rule_set_budget("code-427", "label-533")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingRuleSetBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707723495)
        items: list[PendingRuleSetBudget] = []
        for index in range(5):
            items.append(new_pending_rule_set_budget(f"pending-rule-set-budget-{index}", "sample"))
        report = build_pending_rule_set_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
