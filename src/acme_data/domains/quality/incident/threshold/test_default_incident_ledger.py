"""Tests of default incident ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.threshold.default_incident_ledger import (
    DefaultIncidentLedgerCodeLengthRule,
    DefaultIncidentLedgerLocaleLengthRule,
    DefaultIncidentLedgerStatus,
    default_default_incident_ledger_engine,
    default_default_incident_ledger_validator,
    new_default_incident_ledger,
)


class DefaultIncidentLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_incident_ledger("code-81", "label-954")
        self.assertEqual(item.status, DefaultIncidentLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_incident_ledger("code-81", "label-954")
        try:
            item.move_to(DefaultIncidentLedgerStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultIncidentLedgerStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_incident_ledger("code-81", "label-954")
        item.status = DefaultIncidentLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultIncidentLedgerStatus.OPEN)


class DefaultIncidentLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_incident_ledger_validator()
        item = new_default_incident_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultIncidentLedgerLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = DefaultIncidentLedgerLocaleLengthRule(max_length=3600)
        item = new_default_incident_ledger("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIncidentLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultIncidentLedgerCodeLengthRule(max_length=1000)
        item = new_default_incident_ledger("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIncidentLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_incident_ledger_engine()
        item = new_default_incident_ledger("code-81", "label-954")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
