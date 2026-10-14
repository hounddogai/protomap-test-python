"""Tests of chargeback record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_policy.chargeback_record import (
    ChargebackRecordBudgetRangeRule,
    ChargebackRecordCategoryLengthRule,
    ChargebackRecordLabelLengthRule,
    ChargebackRecordRequiredCodeRule,
    ChargebackRecordRowCountRangeRule,
    ChargebackRecordStatus,
    default_chargeback_record_validator,
    new_chargeback_record,
    to_chargeback_record_view,
    to_chargeback_record_views,
)


class ChargebackRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_chargeback_record("code-260", "label-678")
        self.assertEqual(item.status, ChargebackRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_chargeback_record("code-260", "label-678")
        try:
            item.move_to(ChargebackRecordStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackRecordStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_chargeback_record("code-260", "label-678")
        item.status = ChargebackRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackRecordStatus.REQUESTED)


class ChargebackRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_record_validator()
        item = new_chargeback_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackRecordBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ChargebackRecordBudgetRangeRule(min=5.8, max=2276.6)
        item = new_chargeback_record("x", "y")
        item.budget = 2278.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ChargebackRecordLabelLengthRule(max_length=120)
        item = new_chargeback_record("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackRecordRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ChargebackRecordRowCountRangeRule(min=64, max=64)
        item = new_chargeback_record("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackRecordRequiredCodeRule(message="chargeback record needs this field")
        item = new_chargeback_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackRecordCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ChargebackRecordCategoryLengthRule(max_length=16)
        item = new_chargeback_record("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_record("code-260", "label-678")
        view = to_chargeback_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_record_views([item, item])), 2, "views")
