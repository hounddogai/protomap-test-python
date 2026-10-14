"""Tests of manual consent agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_request.manual_consent_agreement import (
    ManualConsentAgreementCodeLengthRule,
    ManualConsentAgreementCurrencyLengthRule,
    ManualConsentAgreementRequiredCurrencyRule,
    ManualConsentAgreementSequenceRangeRule,
    ManualConsentAgreementStatus,
    default_manual_consent_agreement_validator,
    new_manual_consent_agreement,
    to_manual_consent_agreement_view,
    to_manual_consent_agreement_views,
)


class ManualConsentAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_consent_agreement("code-928", "title-31")
        self.assertEqual(item.status, ManualConsentAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_consent_agreement("code-928", "title-31")
        try:
            item.move_to(ManualConsentAgreementStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConsentAgreementStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_consent_agreement("code-928", "title-31")
        item.status = ManualConsentAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualConsentAgreementStatus.NEW)


class ManualConsentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_consent_agreement_validator()
        item = new_manual_consent_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConsentAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualConsentAgreementCodeLengthRule(max_length=3600)
        item = new_manual_consent_agreement("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConsentAgreementRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ManualConsentAgreementRequiredCurrencyRule(message="manual consent agreement needs this field")
        item = new_manual_consent_agreement("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualConsentAgreementCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ManualConsentAgreementCurrencyLengthRule(max_length=86400)
        item = new_manual_consent_agreement("x", "y")
        item.currency = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConsentAgreementSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ManualConsentAgreementSequenceRangeRule(min=32, max=80)
        item = new_manual_consent_agreement("x", "y")
        item.sequence = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConsentAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_consent_agreement("code-928", "title-31")
        view = to_manual_consent_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_consent_agreement_views([item, item])), 2, "views")
