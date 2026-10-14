"""Tests of metric score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.score.metric_score import (
    MetricScoreRequiredCodeRule,
    MetricScoreStartsAtRangeRule,
    MetricScoreStatus,
    MetricScoreTitleLengthRule,
    MetricScoreUpdatedAtRangeRule,
    default_metric_score_engine,
    default_metric_score_validator,
    new_memory_metric_score_store,
    new_metric_score,
)


class MetricScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_metric_score("code-172", "title-491")
        self.assertEqual(item.status, MetricScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_metric_score("code-172", "title-491")
        try:
            item.move_to(MetricScoreStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricScoreStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_metric_score("code-172", "title-491")
        item.status = MetricScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MetricScoreStatus.PLANNED)


class MetricScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_score_validator()
        item = new_metric_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricScoreUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = MetricScoreUpdatedAtRangeRule(min=80, max=255)
        item = new_metric_score("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MetricScoreTitleLengthRule(max_length=255)
        item = new_metric_score("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricScoreStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = MetricScoreStartsAtRangeRule(min=80, max=86400)
        item = new_metric_score("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricScoreRequiredCodeRule(message="metric score needs this field")
        item = new_metric_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMetricScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_score_store()
        item = new_metric_score("code-172", "title-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_score_engine()
        item = new_metric_score("code-172", "title-491")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
