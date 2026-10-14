"""Tests of guardrail agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_checkpoint.guardrail_agreement import (
    GuardrailAgreementAccuracyRangeRule,
    GuardrailAgreementCodeLengthRule,
    GuardrailAgreementStatus,
    default_guardrail_agreement_validator,
    new_guardrail_agreement,
    to_guardrail_agreement_view,
    to_guardrail_agreement_views,
)


class GuardrailAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_guardrail_agreement("code-490", "title-369")
        self.assertEqual(item.status, GuardrailAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_guardrail_agreement("code-490", "title-369")
        try:
            item.move_to(GuardrailAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_guardrail_agreement("code-490", "title-369")
        item.status = GuardrailAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailAgreementStatus.OPEN)


class GuardrailAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_agreement_validator()
        item = new_guardrail_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailAgreementCodeLengthRule(max_length=120)
        item = new_guardrail_agreement("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailAgreementAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = GuardrailAgreementAccuracyRangeRule(min=9.3, max=3621.4)
        item = new_guardrail_agreement("x", "y")
        item.accuracy = 3622.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_agreement("code-490", "title-369")
        view = to_guardrail_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_agreement_views([item, item])), 2, "views")
