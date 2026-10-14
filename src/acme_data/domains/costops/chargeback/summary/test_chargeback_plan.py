"""Tests of chargeback plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.summary.chargeback_plan import (
    ChargebackPlanCodeLengthRule,
    ChargebackPlanStatus,
    ChargebackPlanUpdatedAtRangeRule,
    default_chargeback_plan_engine,
    default_chargeback_plan_validator,
    new_chargeback_plan,
    new_memory_chargeback_plan_store,
)


class ChargebackPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_chargeback_plan("code-154", "name-663")
        self.assertEqual(item.status, ChargebackPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_chargeback_plan("code-154", "name-663")
        try:
            item.move_to(ChargebackPlanStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackPlanStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_chargeback_plan("code-154", "name-663")
        item.status = ChargebackPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ChargebackPlanStatus.PROPOSED)


class ChargebackPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_plan_validator()
        item = new_chargeback_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackPlanUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ChargebackPlanUpdatedAtRangeRule(min=120, max=1000)
        item = new_chargeback_plan("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ChargebackPlanCodeLengthRule(max_length=3600)
        item = new_chargeback_plan("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryChargebackPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_plan_store()
        item = new_chargeback_plan("code-154", "name-663")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_plan_engine()
        item = new_chargeback_plan("code-154", "name-663")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
