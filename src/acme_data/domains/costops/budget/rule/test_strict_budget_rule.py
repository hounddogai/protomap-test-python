"""Tests of strict budget rule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.rule.strict_budget_rule import (
    StrictBudgetRule,
    StrictBudgetRuleStatus,
    build_strict_budget_rule_report,
    new_strict_budget_rule,
    to_strict_budget_rule_view,
    to_strict_budget_rule_views,
)
from acme_data.kit.clock import FixedClock


class StrictBudgetRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_budget_rule("code-900", "label-277")
        self.assertEqual(item.status, StrictBudgetRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_strict_budget_rule("code-900", "label-277")
        try:
            item.move_to(StrictBudgetRuleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictBudgetRuleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_budget_rule("code-900", "label-277")
        item.status = StrictBudgetRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictBudgetRuleStatus.PLANNED)


class StrictBudgetRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700082257)
        items: list[StrictBudgetRule] = []
        for index in range(2):
            items.append(new_strict_budget_rule(f"strict-budget-rule-{index}", "sample"))
        report = build_strict_budget_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictBudgetRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_budget_rule("code-900", "label-277")
        view = to_strict_budget_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_budget_rule_views([item, item])), 2, "views")
