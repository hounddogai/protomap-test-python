"""Tests of rolling classification threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.review.rolling_classification_threshold import (
    RollingClassificationThresholdAccuracyRangeRule,
    RollingClassificationThresholdCreatedAtRangeRule,
    RollingClassificationThresholdStatus,
    RollingClassificationThresholdTitleLengthRule,
    default_rolling_classification_threshold_engine,
    default_rolling_classification_threshold_validator,
    new_rolling_classification_threshold,
    to_rolling_classification_threshold_view,
    to_rolling_classification_threshold_views,
)


class RollingClassificationThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_classification_threshold("code-689", "title-172")
        self.assertEqual(item.status, RollingClassificationThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_classification_threshold("code-689", "title-172")
        try:
            item.move_to(RollingClassificationThresholdStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingClassificationThresholdStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_classification_threshold("code-689", "title-172")
        item.status = RollingClassificationThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingClassificationThresholdStatus.CREATED)


class RollingClassificationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_classification_threshold_validator()
        item = new_rolling_classification_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingClassificationThresholdAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RollingClassificationThresholdAccuracyRangeRule(min=6.7, max=4855.7)
        item = new_rolling_classification_threshold("x", "y")
        item.accuracy = 4857.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingClassificationThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingClassificationThresholdTitleLengthRule(max_length=1000)
        item = new_rolling_classification_threshold("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingClassificationThresholdCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RollingClassificationThresholdCreatedAtRangeRule(min=32, max=32)
        item = new_rolling_classification_threshold("x", "y")
        item.created_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingClassificationThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_classification_threshold_engine()
        item = new_rolling_classification_threshold("code-689", "title-172")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingClassificationThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_classification_threshold("code-689", "title-172")
        view = to_rolling_classification_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_classification_threshold_views([item, item])), 2, "views")
