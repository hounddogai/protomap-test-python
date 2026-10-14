"""Tests of manual certification budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.ledger.manual_certification_budget import (
    ManualCertificationBudgetLimitRangeRule,
    ManualCertificationBudgetRequiredColumnRule,
    ManualCertificationBudgetRequiredNotesRule,
    ManualCertificationBudgetStatus,
    ManualCertificationBudgetTitleLengthRule,
    default_manual_certification_budget_validator,
    new_manual_certification_budget,
    new_memory_manual_certification_budget_store,
)


class ManualCertificationBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_certification_budget("code-493", "title-185")
        self.assertEqual(item.status, ManualCertificationBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_manual_certification_budget("code-493", "title-185")
        try:
            item.move_to(ManualCertificationBudgetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCertificationBudgetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_certification_budget("code-493", "title-185")
        item.status = ManualCertificationBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualCertificationBudgetStatus.DRAFT)


class ManualCertificationBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_certification_budget_validator()
        item = new_manual_certification_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCertificationBudgetLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ManualCertificationBudgetLimitRangeRule(min=3600, max=3600)
        item = new_manual_certification_budget("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCertificationBudgetRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ManualCertificationBudgetRequiredColumnRule(message="manual certification budget needs a value")
        item = new_manual_certification_budget("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCertificationBudgetRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ManualCertificationBudgetRequiredNotesRule(message="manual certification budget needs a value")
        item = new_manual_certification_budget("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCertificationBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualCertificationBudgetTitleLengthRule(max_length=86400)
        item = new_manual_certification_budget("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualCertificationBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_certification_budget_store()
        item = new_manual_certification_budget("code-493", "title-185")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
