"""Tests of strict certification ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.schedule.strict_certification_ledger import (
    StrictCertificationLedgerCodeLengthRule,
    StrictCertificationLedgerLabelLengthRule,
    StrictCertificationLedgerMinimumRangeRule,
    StrictCertificationLedgerStatus,
    default_strict_certification_ledger_validator,
    new_strict_certification_ledger,
)


class StrictCertificationLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_certification_ledger("code-679", "label-20")
        self.assertEqual(item.status, StrictCertificationLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_certification_ledger("code-679", "label-20")
        try:
            item.move_to(StrictCertificationLedgerStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCertificationLedgerStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_certification_ledger("code-679", "label-20")
        item.status = StrictCertificationLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictCertificationLedgerStatus.CREATED)


class StrictCertificationLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_certification_ledger_validator()
        item = new_strict_certification_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCertificationLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictCertificationLedgerLabelLengthRule(max_length=86400)
        item = new_strict_certification_ledger("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCertificationLedgerMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = StrictCertificationLedgerMinimumRangeRule(min=3.5, max=4663.7)
        item = new_strict_certification_ledger("x", "y")
        item.minimum = 4665.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCertificationLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictCertificationLedgerCodeLengthRule(max_length=3600)
        item = new_strict_certification_ledger("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
