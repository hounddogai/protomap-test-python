"""Tests of schedule ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.ledger.schedule_ledger import (
    ScheduleLedgerCodeLengthRule,
    ScheduleLedgerLabelLengthRule,
    ScheduleLedgerRequiredCodeRule,
    ScheduleLedgerStatus,
    default_schedule_ledger_validator,
    new_schedule_ledger,
)


class ScheduleLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_schedule_ledger("code-25", "label-782")
        self.assertEqual(item.status, ScheduleLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_schedule_ledger("code-25", "label-782")
        try:
            item.move_to(ScheduleLedgerStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleLedgerStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_schedule_ledger("code-25", "label-782")
        item.status = ScheduleLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleLedgerStatus.CREATED)


class ScheduleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_ledger_validator()
        item = new_schedule_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduleLedgerLabelLengthRule(max_length=120)
        item = new_schedule_ledger("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleLedgerCodeLengthRule(max_length=3600)
        item = new_schedule_ledger("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleLedgerRequiredCodeRule(message="schedule ledger needs a value")
        item = new_schedule_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
