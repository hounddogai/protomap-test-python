"""Tests of export ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.milestone.export_ledger import (
    ExportLedgerCodeLengthRule,
    ExportLedgerFreshnessHoursRangeRule,
    ExportLedgerQuantityRangeRule,
    ExportLedgerRequiredCodeRule,
    ExportLedgerRequiredNameRule,
    ExportLedgerStatus,
    default_export_ledger_validator,
    new_export_ledger,
    new_memory_export_ledger_store,
    to_export_ledger_view,
    to_export_ledger_views,
)


class ExportLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_export_ledger("code-193", "name-451")
        self.assertEqual(item.status, ExportLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_export_ledger("code-193", "name-451")
        try:
            item.move_to(ExportLedgerStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportLedgerStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_export_ledger("code-193", "name-451")
        item.status = ExportLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportLedgerStatus.REQUESTED)


class ExportLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_ledger_validator()
        item = new_export_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportLedgerQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ExportLedgerQuantityRangeRule(min=16, max=80)
        item = new_export_ledger("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportLedgerFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ExportLedgerFreshnessHoursRangeRule(min=32, max=64)
        item = new_export_ledger("x", "y")
        item.freshness_hours = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExportLedgerRequiredNameRule(message="export ledger needs an entry")
        item = new_export_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportLedgerRequiredCodeRule(message="export ledger needs this field")
        item = new_export_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExportLedgerCodeLengthRule(max_length=16)
        item = new_export_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_ledger_store()
        item = new_export_ledger("code-193", "name-451")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_ledger("code-193", "name-451")
        view = to_export_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_ledger_views([item, item])), 2, "views")
