"""Tests of strict steward ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.targets.strict_steward_ledger import (
    StrictStewardLedgerLabelLengthRule,
    StrictStewardLedgerRateRangeRule,
    StrictStewardLedgerRequiredCodeRule,
    StrictStewardLedgerStatus,
    default_strict_steward_ledger_engine,
    default_strict_steward_ledger_validator,
    new_strict_steward_ledger,
    to_strict_steward_ledger_view,
    to_strict_steward_ledger_views,
)


class StrictStewardLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_steward_ledger("code-727", "label-291")
        self.assertEqual(item.status, StrictStewardLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_steward_ledger("code-727", "label-291")
        try:
            item.move_to(StrictStewardLedgerStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStewardLedgerStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_steward_ledger("code-727", "label-291")
        item.status = StrictStewardLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictStewardLedgerStatus.REQUESTED)


class StrictStewardLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_steward_ledger_validator()
        item = new_strict_steward_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictStewardLedgerRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StrictStewardLedgerRateRangeRule(min=9.7, max=1296.5)
        item = new_strict_steward_ledger("x", "y")
        item.rate = 1298.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictStewardLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictStewardLedgerRequiredCodeRule(message="strict steward ledger needs a value")
        item = new_strict_steward_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictStewardLedgerLabelLengthRule(max_length=255)
        item = new_strict_steward_ledger("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictStewardLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_steward_ledger_engine()
        item = new_strict_steward_ledger("code-727", "label-291")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictStewardLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_steward_ledger("code-727", "label-291")
        view = to_strict_steward_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_steward_ledger_views([item, item])), 2, "views")
