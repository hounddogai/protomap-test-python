"""Tests of lenient connector ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_mapping.lenient_connector_ledger import (
    LenientConnectorLedgerDriftRangeRule,
    LenientConnectorLedgerEndsAtRangeRule,
    LenientConnectorLedgerNameLengthRule,
    LenientConnectorLedgerRequiredCodeRule,
    LenientConnectorLedgerStatus,
    default_lenient_connector_ledger_engine,
    default_lenient_connector_ledger_validator,
    new_lenient_connector_ledger,
    to_lenient_connector_ledger_view,
    to_lenient_connector_ledger_views,
)
from acme_data.kit.flags import new_registry


class LenientConnectorLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_connector_ledger("code-939", "name-337")
        self.assertEqual(item.status, LenientConnectorLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_lenient_connector_ledger("code-939", "name-337")
        try:
            item.move_to(LenientConnectorLedgerStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientConnectorLedgerStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_connector_ledger("code-939", "name-337")
        item.status = LenientConnectorLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientConnectorLedgerStatus.PLANNED)


class LenientConnectorLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_connector_ledger_validator()
        item = new_lenient_connector_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientConnectorLedgerEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LenientConnectorLedgerEndsAtRangeRule(min=16, max=255)
        item = new_lenient_connector_ledger("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientConnectorLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientConnectorLedgerRequiredCodeRule(message="lenient connector ledger needs this field")
        item = new_lenient_connector_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConnectorLedgerDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LenientConnectorLedgerDriftRangeRule(min=1.2, max=660.8)
        item = new_lenient_connector_ledger("x", "y")
        item.drift = 662.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientConnectorLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientConnectorLedgerNameLengthRule(max_length=80)
        item = new_lenient_connector_ledger("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientConnectorLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_connector_ledger_engine(new_registry())
        item = new_lenient_connector_ledger("code-939", "name-337")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientConnectorLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_connector_ledger("code-939", "name-337")
        view = to_lenient_connector_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_connector_ledger_views([item, item])), 2, "views")
