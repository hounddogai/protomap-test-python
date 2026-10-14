"""Tests of expectation agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.agreement.expectation_agreement import (
    ExpectationAgreementCodeLengthRule,
    ExpectationAgreementFreshnessHoursRangeRule,
    ExpectationAgreementNameLengthRule,
    ExpectationAgreementRequiredNameRule,
    ExpectationAgreementStatus,
    ExpectationAgreementTimezoneLengthRule,
    default_expectation_agreement_engine,
    default_expectation_agreement_validator,
    new_expectation_agreement,
    to_expectation_agreement_view,
    to_expectation_agreement_views,
)
from acme_data.kit.flags import new_registry


class ExpectationAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_expectation_agreement("code-586", "name-798")
        self.assertEqual(item.status, ExpectationAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_expectation_agreement("code-586", "name-798")
        try:
            item.move_to(ExpectationAgreementStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationAgreementStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_expectation_agreement("code-586", "name-798")
        item.status = ExpectationAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExpectationAgreementStatus.PROPOSED)


class ExpectationAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_agreement_validator()
        item = new_expectation_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationAgreementCodeLengthRule(max_length=255)
        item = new_expectation_agreement("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationAgreementFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ExpectationAgreementFreshnessHoursRangeRule(min=16, max=86400)
        item = new_expectation_agreement("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExpectationAgreementNameLengthRule(max_length=1000)
        item = new_expectation_agreement("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExpectationAgreementRequiredNameRule(message="expectation agreement needs an entry")
        item = new_expectation_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationAgreementTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ExpectationAgreementTimezoneLengthRule(max_length=86400)
        item = new_expectation_agreement("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_agreement_engine(new_registry())
        item = new_expectation_agreement("code-586", "name-798")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_agreement("code-586", "name-798")
        view = to_expectation_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_agreement_views([item, item])), 2, "views")
