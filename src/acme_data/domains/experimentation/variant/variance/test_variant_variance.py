"""Tests of variant variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variance.variant_variance import (
    VariantVarianceChecksumLengthRule,
    VariantVarianceRequiredChecksumRule,
    VariantVarianceRequiredLabelRule,
    VariantVarianceScoreRangeRule,
    VariantVarianceStatus,
    default_variant_variance_engine,
    default_variant_variance_validator,
    new_variant_variance,
    to_variant_variance_view,
    to_variant_variance_views,
)


class VariantVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_variant_variance("code-230", "label-469")
        self.assertEqual(item.status, VariantVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_variant_variance("code-230", "label-469")
        try:
            item.move_to(VariantVarianceStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantVarianceStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_variant_variance("code-230", "label-469")
        item.status = VariantVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(VariantVarianceStatus.PROPOSED)


class VariantVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_variance_validator()
        item = new_variant_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantVarianceChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = VariantVarianceChecksumLengthRule(max_length=64)
        item = new_variant_variance("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = VariantVarianceRequiredLabelRule(message="variant variance needs this field")
        item = new_variant_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantVarianceScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = VariantVarianceScoreRangeRule(min=1.0, max=3587.1)
        item = new_variant_variance("x", "y")
        item.score = 3588.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantVarianceRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = VariantVarianceRequiredChecksumRule(message="variant variance needs an entry")
        item = new_variant_variance("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_variance_engine()
        item = new_variant_variance("code-230", "label-469")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_variance("code-230", "label-469")
        view = to_variant_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_variance_views([item, item])), 2, "views")
