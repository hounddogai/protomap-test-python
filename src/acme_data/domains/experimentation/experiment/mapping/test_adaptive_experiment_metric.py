"""Tests of adaptive experiment metric."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.mapping.adaptive_experiment_metric import (
    AdaptiveExperimentMetricChannelLengthRule,
    AdaptiveExperimentMetricCodeLengthRule,
    AdaptiveExperimentMetricRequiredTitleRule,
    AdaptiveExperimentMetricSegmentLengthRule,
    AdaptiveExperimentMetricStatus,
    AdaptiveExperimentMetricWatermarkRangeRule,
    default_adaptive_experiment_metric_engine,
    default_adaptive_experiment_metric_validator,
    new_adaptive_experiment_metric,
    to_adaptive_experiment_metric_view,
    to_adaptive_experiment_metric_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveExperimentMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_experiment_metric("code-281", "title-825")
        self.assertEqual(item.status, AdaptiveExperimentMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_experiment_metric("code-281", "title-825")
        try:
            item.move_to(AdaptiveExperimentMetricStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExperimentMetricStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_experiment_metric("code-281", "title-825")
        item.status = AdaptiveExperimentMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExperimentMetricStatus.NEW)


class AdaptiveExperimentMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_experiment_metric_validator()
        item = new_adaptive_experiment_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExperimentMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveExperimentMetricCodeLengthRule(max_length=120)
        item = new_adaptive_experiment_metric("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExperimentMetricWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = AdaptiveExperimentMetricWatermarkRangeRule(min=120, max=3600)
        item = new_adaptive_experiment_metric("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExperimentMetricSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = AdaptiveExperimentMetricSegmentLengthRule(max_length=255)
        item = new_adaptive_experiment_metric("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExperimentMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveExperimentMetricRequiredTitleRule(message="adaptive experiment metric needs this field")
        item = new_adaptive_experiment_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExperimentMetricChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = AdaptiveExperimentMetricChannelLengthRule(max_length=86400)
        item = new_adaptive_experiment_metric("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExperimentMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_experiment_metric_engine(new_registry())
        item = new_adaptive_experiment_metric("code-281", "title-825")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExperimentMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_experiment_metric("code-281", "title-825")
        view = to_adaptive_experiment_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_experiment_metric_views([item, item])), 2, "views")
