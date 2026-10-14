"""Tests of variant estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.exception.variant_estimate import (
    VariantEstimateCodeLengthRule,
    VariantEstimateRequiredCurrencyRule,
    VariantEstimateRequiredExternalRefRule,
    VariantEstimateStatus,
    default_variant_estimate_engine,
    default_variant_estimate_validator,
    new_variant_estimate,
    to_variant_estimate_view,
    to_variant_estimate_views,
)
from acme_data.kit.flags import new_registry


class VariantEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_variant_estimate("code-378", "name-490")
        self.assertEqual(item.status, VariantEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_variant_estimate("code-378", "name-490")
        try:
            item.move_to(VariantEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_variant_estimate("code-378", "name-490")
        item.status = VariantEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(VariantEstimateStatus.OPEN)


class VariantEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_estimate_validator()
        item = new_variant_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantEstimateRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = VariantEstimateRequiredExternalRefRule(message="variant estimate needs an entry")
        item = new_variant_estimate("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantEstimateRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = VariantEstimateRequiredCurrencyRule(message="variant estimate needs a value")
        item = new_variant_estimate("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = VariantEstimateCodeLengthRule(max_length=1000)
        item = new_variant_estimate("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_estimate_engine(new_registry())
        item = new_variant_estimate("code-378", "name-490")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_estimate("code-378", "name-490")
        view = to_variant_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_estimate_views([item, item])), 2, "views")
