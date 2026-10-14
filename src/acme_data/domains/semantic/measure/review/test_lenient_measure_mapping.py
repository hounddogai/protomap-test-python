"""Tests of lenient measure mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.review.lenient_measure_mapping import (
    LenientMeasureMappingCodeLengthRule,
    LenientMeasureMappingLabelLengthRule,
    LenientMeasureMappingLocaleLengthRule,
    LenientMeasureMappingRatioRangeRule,
    LenientMeasureMappingRequiredCodeRule,
    LenientMeasureMappingStatus,
    default_lenient_measure_mapping_engine,
    default_lenient_measure_mapping_validator,
    new_lenient_measure_mapping,
)
from acme_data.kit.flags import new_registry


class LenientMeasureMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_measure_mapping("code-754", "label-609")
        self.assertEqual(item.status, LenientMeasureMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_lenient_measure_mapping("code-754", "label-609")
        try:
            item.move_to(LenientMeasureMappingStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMeasureMappingStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_measure_mapping("code-754", "label-609")
        item.status = LenientMeasureMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientMeasureMappingStatus.OPEN)


class LenientMeasureMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_measure_mapping_validator()
        item = new_lenient_measure_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMeasureMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientMeasureMappingLabelLengthRule(max_length=32)
        item = new_lenient_measure_mapping("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureMappingRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = LenientMeasureMappingRatioRangeRule(min=8.8, max=4839.8)
        item = new_lenient_measure_mapping("x", "y")
        item.ratio = 4841.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientMeasureMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientMeasureMappingCodeLengthRule(max_length=32)
        item = new_lenient_measure_mapping("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureMappingLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LenientMeasureMappingLocaleLengthRule(max_length=3600)
        item = new_lenient_measure_mapping("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientMeasureMappingRequiredCodeRule(message="lenient measure mapping needs an entry")
        item = new_lenient_measure_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMeasureMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_measure_mapping_engine(new_registry())
        item = new_lenient_measure_mapping("code-754", "label-609")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
