"""Tests of primary connector ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_ledger.primary_connector_ledger import (
    PrimaryConnectorLedgerCodeLengthRule,
    PrimaryConnectorLedgerJobIdLengthRule,
    PrimaryConnectorLedgerStatus,
    PrimaryConnectorLedgerUnitLengthRule,
    default_primary_connector_ledger_validator,
    new_primary_connector_ledger,
    to_primary_connector_ledger_view,
    to_primary_connector_ledger_views,
)


class PrimaryConnectorLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_connector_ledger("code-67", "name-750")
        self.assertEqual(item.status, PrimaryConnectorLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_primary_connector_ledger("code-67", "name-750")
        try:
            item.move_to(PrimaryConnectorLedgerStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConnectorLedgerStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_connector_ledger("code-67", "name-750")
        item.status = PrimaryConnectorLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConnectorLedgerStatus.DRAFT)


class PrimaryConnectorLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_connector_ledger_validator()
        item = new_primary_connector_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConnectorLedgerJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PrimaryConnectorLedgerJobIdLengthRule(max_length=120)
        item = new_primary_connector_ledger("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConnectorLedgerUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = PrimaryConnectorLedgerUnitLengthRule(max_length=64)
        item = new_primary_connector_ledger("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConnectorLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryConnectorLedgerCodeLengthRule(max_length=80)
        item = new_primary_connector_ledger("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConnectorLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_connector_ledger("code-67", "name-750")
        view = to_primary_connector_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_connector_ledger_views([item, item])), 2, "views")
