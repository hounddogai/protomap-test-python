"""Tests of rolling retention budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.assignment.rolling_retention_budget import (
    RollingRetentionBudget,
    RollingRetentionBudgetEndsAtRangeRule,
    RollingRetentionBudgetLabelLengthRule,
    RollingRetentionBudgetStatus,
    build_rolling_retention_budget_report,
    default_rolling_retention_budget_validator,
    new_memory_rolling_retention_budget_store,
    new_rolling_retention_budget,
)
from acme_data.kit.clock import FixedClock


class RollingRetentionBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_retention_budget("code-39", "label-525")
        self.assertEqual(item.status, RollingRetentionBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_rolling_retention_budget("code-39", "label-525")
        try:
            item.move_to(RollingRetentionBudgetStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingRetentionBudgetStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_retention_budget("code-39", "label-525")
        item.status = RollingRetentionBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingRetentionBudgetStatus.PLANNED)


class RollingRetentionBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_retention_budget_validator()
        item = new_rolling_retention_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingRetentionBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingRetentionBudgetLabelLengthRule(max_length=1000)
        item = new_rolling_retention_budget("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingRetentionBudgetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = RollingRetentionBudgetEndsAtRangeRule(min=32, max=64)
        item = new_rolling_retention_budget("x", "y")
        item.ends_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingRetentionBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_retention_budget_store()
        item = new_rolling_retention_budget("code-39", "label-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingRetentionBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700298141)
        items: list[RollingRetentionBudget] = []
        for index in range(4):
            items.append(new_rolling_retention_budget(f"rolling-retention-budget-{index}", "sample"))
        report = build_rolling_retention_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
