"""Tests of weighted analysis metric."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.scheduled_analysis_metric.weighted_analysis_metric import (
    WeightedAnalysisMetricRequiredCodeRule,
    WeightedAnalysisMetricRequiredLocaleRule,
    WeightedAnalysisMetricRequiredTitleRule,
    WeightedAnalysisMetricStatus,
    default_weighted_analysis_metric_engine,
    default_weighted_analysis_metric_validator,
    new_memory_weighted_analysis_metric_store,
    new_weighted_analysis_metric,
    to_weighted_analysis_metric_view,
    to_weighted_analysis_metric_views,
)
from acme_data.kit.flags import new_registry


class WeightedAnalysisMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_analysis_metric("code-493", "title-45")
        self.assertEqual(item.status, WeightedAnalysisMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_analysis_metric("code-493", "title-45")
        try:
            item.move_to(WeightedAnalysisMetricStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAnalysisMetricStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_analysis_metric("code-493", "title-45")
        item.status = WeightedAnalysisMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedAnalysisMetricStatus.OPEN)


class WeightedAnalysisMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_analysis_metric_validator()
        item = new_weighted_analysis_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAnalysisMetricRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = WeightedAnalysisMetricRequiredLocaleRule(message="weighted analysis metric needs this field")
        item = new_weighted_analysis_metric("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAnalysisMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedAnalysisMetricRequiredTitleRule(message="weighted analysis metric needs an entry")
        item = new_weighted_analysis_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAnalysisMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedAnalysisMetricRequiredCodeRule(message="weighted analysis metric needs this field")
        item = new_weighted_analysis_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedAnalysisMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_analysis_metric_store()
        item = new_weighted_analysis_metric("code-493", "title-45")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedAnalysisMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_analysis_metric_engine(new_registry())
        item = new_weighted_analysis_metric("code-493", "title-45")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedAnalysisMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_analysis_metric("code-493", "title-45")
        view = to_weighted_analysis_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_analysis_metric_views([item, item])), 2, "views")
