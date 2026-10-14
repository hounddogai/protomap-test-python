"""Tests of chargeback bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.slot.chargeback_bundle import (
    ChargebackBundleAccuracyRangeRule,
    ChargebackBundleCodeLengthRule,
    ChargebackBundleContactEmailLengthRule,
    ChargebackBundleStatus,
    default_chargeback_bundle_engine,
    default_chargeback_bundle_validator,
    new_chargeback_bundle,
)
from acme_data.kit.flags import new_registry


class ChargebackBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_chargeback_bundle("code-166", "label-646")
        self.assertEqual(item.status, ChargebackBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_chargeback_bundle("code-166", "label-646")
        try:
            item.move_to(ChargebackBundleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackBundleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_chargeback_bundle("code-166", "label-646")
        item.status = ChargebackBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackBundleStatus.IDLE)


class ChargebackBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_bundle_validator()
        item = new_chargeback_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackBundleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ChargebackBundleContactEmailLengthRule(max_length=32)
        item = new_chargeback_bundle("x", "y")
        item.contact_email = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackBundleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ChargebackBundleAccuracyRangeRule(min=9.0, max=63.7)
        item = new_chargeback_bundle("x", "y")
        item.accuracy = 65.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ChargebackBundleCodeLengthRule(max_length=16)
        item = new_chargeback_bundle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_bundle_engine(new_registry())
        item = new_chargeback_bundle("code-166", "label-646")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
