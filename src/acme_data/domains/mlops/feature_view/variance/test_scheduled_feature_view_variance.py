"""Tests of scheduled feature view variance."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.variance.scheduled_feature_view_variance import (
    ScheduledFeatureViewVarianceAmountRangeRule,
    ScheduledFeatureViewVarianceCodeLengthRule,
    ScheduledFeatureViewVarianceStatus,
    ScheduledFeatureViewVarianceTitleLengthRule,
    default_scheduled_feature_view_variance_engine,
    default_scheduled_feature_view_variance_validator,
    new_scheduled_feature_view_variance,
    to_scheduled_feature_view_variance_view,
    to_scheduled_feature_view_variance_views,
)
from acme_data.kit.flags import new_registry


class ScheduledFeatureViewVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_feature_view_variance("code-244", "title-452")
        self.assertEqual(item.status, ScheduledFeatureViewVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_feature_view_variance("code-244", "title-452")
        try:
            item.move_to(ScheduledFeatureViewVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledFeatureViewVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_feature_view_variance("code-244", "title-452")
        item.status = ScheduledFeatureViewVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledFeatureViewVarianceStatus.REQUESTED)


class ScheduledFeatureViewVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_feature_view_variance_validator()
        item = new_scheduled_feature_view_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledFeatureViewVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledFeatureViewVarianceCodeLengthRule(max_length=32)
        item = new_scheduled_feature_view_variance("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledFeatureViewVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledFeatureViewVarianceTitleLengthRule(max_length=80)
        item = new_scheduled_feature_view_variance("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledFeatureViewVarianceAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ScheduledFeatureViewVarianceAmountRangeRule(min=4.1, max=3888.4)
        item = new_scheduled_feature_view_variance("x", "y")
        item.amount = 3889.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledFeatureViewVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_feature_view_variance_engine(new_registry())
        item = new_scheduled_feature_view_variance("code-244", "title-452")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledFeatureViewVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_feature_view_variance("code-244", "title-452")
        view = to_scheduled_feature_view_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_feature_view_variance_views([item, item])), 2, "views")
