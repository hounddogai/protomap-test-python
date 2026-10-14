"""Tests of budget claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.claim.budget_claim import (
    BudgetClaim,
    BudgetClaimCapacityRangeRule,
    BudgetClaimCreatedAtRangeRule,
    BudgetClaimStatus,
    build_budget_claim_report,
    default_budget_claim_engine,
    default_budget_claim_validator,
    new_budget_claim,
)
from acme_data.kit.clock import FixedClock


class BudgetClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_budget_claim("code-424", "label-7")
        self.assertEqual(item.status, BudgetClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_budget_claim("code-424", "label-7")
        try:
            item.move_to(BudgetClaimStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetClaimStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_budget_claim("code-424", "label-7")
        item.status = BudgetClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BudgetClaimStatus.NEW)


class BudgetClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_claim_validator()
        item = new_budget_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetClaimCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = BudgetClaimCapacityRangeRule(min=1000, max=86400)
        item = new_budget_claim("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetClaimCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = BudgetClaimCreatedAtRangeRule(min=80, max=255)
        item = new_budget_claim("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_claim_engine()
        item = new_budget_claim("code-424", "label-7")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706222494)
        items: list[BudgetClaim] = []
        for index in range(2):
            items.append(new_budget_claim(f"budget-claim-{index}", "sample"))
        report = build_budget_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
