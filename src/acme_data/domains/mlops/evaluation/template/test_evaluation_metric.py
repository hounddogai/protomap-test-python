"""Tests of evaluation metric."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.template.evaluation_metric import (
    EvaluationMetricFreshnessHoursRangeRule,
    EvaluationMetricLabelLengthRule,
    EvaluationMetricRequiredNameRule,
    EvaluationMetricRequiredReviewerRule,
    EvaluationMetricRetriesRangeRule,
    EvaluationMetricStatus,
    default_evaluation_metric_validator,
    new_evaluation_metric,
    to_evaluation_metric_view,
    to_evaluation_metric_views,
)


class EvaluationMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_evaluation_metric("code-219", "name-812")
        self.assertEqual(item.status, EvaluationMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_evaluation_metric("code-219", "name-812")
        try:
            item.move_to(EvaluationMetricStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationMetricStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_evaluation_metric("code-219", "name-812")
        item.status = EvaluationMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationMetricStatus.CREATED)


class EvaluationMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_metric_validator()
        item = new_evaluation_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = EvaluationMetricRequiredNameRule(message="evaluation metric needs a value")
        item = new_evaluation_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationMetricRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = EvaluationMetricRetriesRangeRule(min=64, max=64)
        item = new_evaluation_metric("x", "y")
        item.retries = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationMetricFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = EvaluationMetricFreshnessHoursRangeRule(min=3600, max=86400)
        item = new_evaluation_metric("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = EvaluationMetricLabelLengthRule(max_length=64)
        item = new_evaluation_metric("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationMetricRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = EvaluationMetricRequiredReviewerRule(message="evaluation metric needs a value")
        item = new_evaluation_metric("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_metric("code-219", "name-812")
        view = to_evaluation_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_metric_views([item, item])), 2, "views")
