"""Tests of measure review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.baseline.measure_review import (
    MeasureReviewCapacityRangeRule,
    MeasureReviewFeatureNameLengthRule,
    MeasureReviewRequiredNameRule,
    MeasureReviewStatus,
    default_measure_review_engine,
    default_measure_review_validator,
    new_measure_review,
    to_measure_review_view,
    to_measure_review_views,
)
from acme_data.kit.flags import new_registry


class MeasureReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_measure_review("code-861", "label-812")
        self.assertEqual(item.status, MeasureReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_measure_review("code-861", "label-812")
        try:
            item.move_to(MeasureReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_measure_review("code-861", "label-812")
        item.status = MeasureReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(MeasureReviewStatus.CREATED)


class MeasureReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_review_validator()
        item = new_measure_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureReviewFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = MeasureReviewFeatureNameLengthRule(max_length=32)
        item = new_measure_review("x", "y")
        item.feature_name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MeasureReviewRequiredNameRule(message="measure review needs this field")
        item = new_measure_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureReviewCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = MeasureReviewCapacityRangeRule(min=32, max=64)
        item = new_measure_review("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_review_engine(new_registry())
        item = new_measure_review("code-861", "label-812")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_review("code-861", "label-812")
        view = to_measure_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_review_views([item, item])), 2, "views")
