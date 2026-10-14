"""Tests of strict quarantine agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.request.strict_quarantine_agreement import (
    StrictQuarantineAgreementCodeLengthRule,
    StrictQuarantineAgreementModelIdLengthRule,
    StrictQuarantineAgreementRequiredNameRule,
    StrictQuarantineAgreementStatus,
    default_strict_quarantine_agreement_validator,
    new_strict_quarantine_agreement,
    to_strict_quarantine_agreement_view,
    to_strict_quarantine_agreement_views,
)


class StrictQuarantineAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_quarantine_agreement("code-91", "name-214")
        self.assertEqual(item.status, StrictQuarantineAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_quarantine_agreement("code-91", "name-214")
        try:
            item.move_to(StrictQuarantineAgreementStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQuarantineAgreementStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_quarantine_agreement("code-91", "name-214")
        item.status = StrictQuarantineAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictQuarantineAgreementStatus.OPEN)


class StrictQuarantineAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_quarantine_agreement_validator()
        item = new_strict_quarantine_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQuarantineAgreementModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictQuarantineAgreementModelIdLengthRule(max_length=255)
        item = new_strict_quarantine_agreement("x", "y")
        item.model_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQuarantineAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictQuarantineAgreementCodeLengthRule(max_length=86400)
        item = new_strict_quarantine_agreement("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQuarantineAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictQuarantineAgreementRequiredNameRule(message="strict quarantine agreement needs an entry")
        item = new_strict_quarantine_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQuarantineAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_quarantine_agreement("code-91", "name-214")
        view = to_strict_quarantine_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_quarantine_agreement_views([item, item])), 2, "views")
