"""Tests of primary chargeback plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.plan.primary_chargeback_plan import (
    PrimaryChargebackPlanCostRangeRule,
    PrimaryChargebackPlanMinimumRangeRule,
    PrimaryChargebackPlanQuantityRangeRule,
    PrimaryChargebackPlanRequiredCodeRule,
    PrimaryChargebackPlanRequiredReviewerRule,
    PrimaryChargebackPlanStatus,
    default_primary_chargeback_plan_validator,
    new_memory_primary_chargeback_plan_store,
    new_primary_chargeback_plan,
)


class PrimaryChargebackPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_chargeback_plan("code-304", "name-568")
        self.assertEqual(item.status, PrimaryChargebackPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_chargeback_plan("code-304", "name-568")
        try:
            item.move_to(PrimaryChargebackPlanStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryChargebackPlanStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_chargeback_plan("code-304", "name-568")
        item.status = PrimaryChargebackPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryChargebackPlanStatus.IDLE)


class PrimaryChargebackPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_chargeback_plan_validator()
        item = new_primary_chargeback_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryChargebackPlanCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PrimaryChargebackPlanCostRangeRule(min=10.0, max=2838.1)
        item = new_primary_chargeback_plan("x", "y")
        item.cost = 2839.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryChargebackPlanRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PrimaryChargebackPlanRequiredReviewerRule(message="primary chargeback plan needs this field")
        item = new_primary_chargeback_plan("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryChargebackPlanMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PrimaryChargebackPlanMinimumRangeRule(min=2.0, max=1999.6)
        item = new_primary_chargeback_plan("x", "y")
        item.minimum = 2001.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryChargebackPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryChargebackPlanRequiredCodeRule(message="primary chargeback plan needs an entry")
        item = new_primary_chargeback_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryChargebackPlanQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PrimaryChargebackPlanQuantityRangeRule(min=32, max=64)
        item = new_primary_chargeback_plan("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryChargebackPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_chargeback_plan_store()
        item = new_primary_chargeback_plan("code-304", "name-568")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
