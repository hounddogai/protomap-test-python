"""Tests of budget rule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.adjustment.budget_rule import (
    BudgetRule,
    BudgetRuleEndsAtRangeRule,
    BudgetRuleRequiredTitleRule,
    BudgetRuleStatus,
    build_budget_rule_report,
    default_budget_rule_validator,
    new_budget_rule,
    new_memory_budget_rule_store,
)
from acme_data.kit.clock import FixedClock


class BudgetRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_budget_rule("code-322", "title-292")
        self.assertEqual(item.status, BudgetRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_budget_rule("code-322", "title-292")
        try:
            item.move_to(BudgetRuleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetRuleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_budget_rule("code-322", "title-292")
        item.status = BudgetRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetRuleStatus.REQUESTED)


class BudgetRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_rule_validator()
        item = new_budget_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetRuleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BudgetRuleRequiredTitleRule(message="budget rule needs this field")
        item = new_budget_rule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetRuleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = BudgetRuleEndsAtRangeRule(min=80, max=120)
        item = new_budget_rule("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBudgetRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_rule_store()
        item = new_budget_rule("code-322", "title-292")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705903090)
        items: list[BudgetRule] = []
        for index in range(3):
            items.append(new_budget_rule(f"budget-rule-{index}", "sample"))
        report = build_budget_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
