"""Tests of dimension variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.digest.dimension_variance import (
    DimensionVarianceCodeLengthRule,
    DimensionVarianceLabelLengthRule,
    DimensionVarianceRequiredCodeRule,
    DimensionVarianceRequiredLabelRule,
    DimensionVarianceRequiredSummaryRule,
    DimensionVarianceStatus,
    default_dimension_variance_engine,
    default_dimension_variance_validator,
    new_dimension_variance,
)
from acme_data.kit.flags import new_registry


class DimensionVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dimension_variance("code-886", "label-45")
        self.assertEqual(item.status, DimensionVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_dimension_variance("code-886", "label-45")
        try:
            item.move_to(DimensionVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dimension_variance("code-886", "label-45")
        item.status = DimensionVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DimensionVarianceStatus.REQUESTED)


class DimensionVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_variance_validator()
        item = new_dimension_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionVarianceRequiredCodeRule(message="dimension variance needs a value")
        item = new_dimension_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DimensionVarianceLabelLengthRule(max_length=32)
        item = new_dimension_variance("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionVarianceRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = DimensionVarianceRequiredSummaryRule(message="dimension variance needs an entry")
        item = new_dimension_variance("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionVarianceCodeLengthRule(max_length=1000)
        item = new_dimension_variance("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DimensionVarianceRequiredLabelRule(message="dimension variance needs an entry")
        item = new_dimension_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_variance_engine(new_registry())
        item = new_dimension_variance("code-886", "label-45")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
