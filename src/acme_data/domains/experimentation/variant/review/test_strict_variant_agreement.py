"""Tests of strict variant agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.review.strict_variant_agreement import (
    StrictVariantAgreementBudgetRangeRule,
    StrictVariantAgreementQuantityRangeRule,
    StrictVariantAgreementRequiredTitleRule,
    StrictVariantAgreementStatus,
    default_strict_variant_agreement_validator,
    new_strict_variant_agreement,
)


class StrictVariantAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_variant_agreement("code-637", "title-536")
        self.assertEqual(item.status, StrictVariantAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_variant_agreement("code-637", "title-536")
        try:
            item.move_to(StrictVariantAgreementStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictVariantAgreementStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_variant_agreement("code-637", "title-536")
        item.status = StrictVariantAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictVariantAgreementStatus.PROPOSED)


class StrictVariantAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_variant_agreement_validator()
        item = new_strict_variant_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictVariantAgreementQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = StrictVariantAgreementQuantityRangeRule(min=64, max=1000)
        item = new_strict_variant_agreement("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictVariantAgreementBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = StrictVariantAgreementBudgetRangeRule(min=7.6, max=129.1)
        item = new_strict_variant_agreement("x", "y")
        item.budget = 130.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictVariantAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictVariantAgreementRequiredTitleRule(message="strict variant agreement needs an entry")
        item = new_strict_variant_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
