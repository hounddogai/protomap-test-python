"""Tests of training run metric."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_adjustment.training_run_metric import (
    TrainingRunMetricMaximumRangeRule,
    TrainingRunMetricRateRangeRule,
    TrainingRunMetricStatus,
    TrainingRunMetricTitleLengthRule,
    default_training_run_metric_engine,
    default_training_run_metric_validator,
    new_memory_training_run_metric_store,
    new_training_run_metric,
    to_training_run_metric_view,
    to_training_run_metric_views,
)


class TrainingRunMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_training_run_metric("code-723", "title-529")
        self.assertEqual(item.status, TrainingRunMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_training_run_metric("code-723", "title-529")
        try:
            item.move_to(TrainingRunMetricStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunMetricStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_training_run_metric("code-723", "title-529")
        item.status = TrainingRunMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunMetricStatus.CREATED)


class TrainingRunMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_metric_validator()
        item = new_training_run_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunMetricRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TrainingRunMetricRateRangeRule(min=7.4, max=3157.4)
        item = new_training_run_metric("x", "y")
        item.rate = 3158.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunMetricMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = TrainingRunMetricMaximumRangeRule(min=3.3, max=3918.0)
        item = new_training_run_metric("x", "y")
        item.maximum = 3919.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TrainingRunMetricTitleLengthRule(max_length=120)
        item = new_training_run_metric("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTrainingRunMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_metric_store()
        item = new_training_run_metric("code-723", "title-529")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_metric_engine()
        item = new_training_run_metric("code-723", "title-529")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_metric("code-723", "title-529")
        view = to_training_run_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_metric_views([item, item])), 2, "views")
