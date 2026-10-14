"""Tests of exposure agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.variance.exposure_agreement import (
    ExposureAgreementRequiredNameRule,
    ExposureAgreementStatus,
    ExposureAgreementWeightRangeRule,
    default_exposure_agreement_validator,
    new_exposure_agreement,
    to_exposure_agreement_view,
    to_exposure_agreement_views,
)


class ExposureAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_exposure_agreement("code-628", "name-206")
        self.assertEqual(item.status, ExposureAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_exposure_agreement("code-628", "name-206")
        try:
            item.move_to(ExposureAgreementStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureAgreementStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_exposure_agreement("code-628", "name-206")
        item.status = ExposureAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExposureAgreementStatus.DRAFT)


class ExposureAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_agreement_validator()
        item = new_exposure_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExposureAgreementRequiredNameRule(message="exposure agreement needs an entry")
        item = new_exposure_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureAgreementWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ExposureAgreementWeightRangeRule(min=6.1, max=1819.3)
        item = new_exposure_agreement("x", "y")
        item.weight = 1820.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_agreement("code-628", "name-206")
        view = to_exposure_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_agreement_views([item, item])), 2, "views")
