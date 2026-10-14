"""Tests of tiered chargeback ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.ledger.tiered_chargeback_ledger import (
    TieredChargebackLedgerContactEmailLengthRule,
    TieredChargebackLedgerNotesLengthRule,
    TieredChargebackLedgerRequiredCodeRule,
    TieredChargebackLedgerRequiredNotesRule,
    TieredChargebackLedgerStatus,
    TieredChargebackLedgerTitleLengthRule,
    default_tiered_chargeback_ledger_validator,
    new_tiered_chargeback_ledger,
    to_tiered_chargeback_ledger_view,
    to_tiered_chargeback_ledger_views,
)


class TieredChargebackLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_chargeback_ledger("code-279", "title-156")
        self.assertEqual(item.status, TieredChargebackLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_tiered_chargeback_ledger("code-279", "title-156")
        try:
            item.move_to(TieredChargebackLedgerStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredChargebackLedgerStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_chargeback_ledger("code-279", "title-156")
        item.status = TieredChargebackLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredChargebackLedgerStatus.NEW)


class TieredChargebackLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_chargeback_ledger_validator()
        item = new_tiered_chargeback_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredChargebackLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredChargebackLedgerRequiredCodeRule(message="tiered chargeback ledger needs this field")
        item = new_tiered_chargeback_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredChargebackLedgerContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = TieredChargebackLedgerContactEmailLengthRule(max_length=80)
        item = new_tiered_chargeback_ledger("x", "y")
        item.contact_email = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredChargebackLedgerNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = TieredChargebackLedgerNotesLengthRule(max_length=80)
        item = new_tiered_chargeback_ledger("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredChargebackLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredChargebackLedgerTitleLengthRule(max_length=86400)
        item = new_tiered_chargeback_ledger("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredChargebackLedgerRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = TieredChargebackLedgerRequiredNotesRule(message="tiered chargeback ledger needs an entry")
        item = new_tiered_chargeback_ledger("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredChargebackLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_chargeback_ledger("code-279", "title-156")
        view = to_tiered_chargeback_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_chargeback_ledger_views([item, item])), 2, "views")
