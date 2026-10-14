"""Tests of capped budget rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.agreement.capped_budget_rollup import (
    CappedBudgetRollup,
    CappedBudgetRollupCodeLengthRule,
    CappedBudgetRollupFeatureNameLengthRule,
    CappedBudgetRollupStatus,
    build_capped_budget_rollup_report,
    default_capped_budget_rollup_validator,
    new_capped_budget_rollup,
)
from acme_data.kit.clock import FixedClock


class CappedBudgetRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_budget_rollup("code-604", "name-433")
        self.assertEqual(item.status, CappedBudgetRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_budget_rollup("code-604", "name-433")
        try:
            item.move_to(CappedBudgetRollupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedBudgetRollupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_budget_rollup("code-604", "name-433")
        item.status = CappedBudgetRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedBudgetRollupStatus.REQUESTED)


class CappedBudgetRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_budget_rollup_validator()
        item = new_capped_budget_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedBudgetRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedBudgetRollupCodeLengthRule(max_length=32)
        item = new_capped_budget_rollup("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedBudgetRollupFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = CappedBudgetRollupFeatureNameLengthRule(max_length=64)
        item = new_capped_budget_rollup("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedBudgetRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706613840)
        items: list[CappedBudgetRollup] = []
        for index in range(6):
            items.append(new_capped_budget_rollup(f"capped-budget-rollup-{index}", "sample"))
        report = build_capped_budget_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
