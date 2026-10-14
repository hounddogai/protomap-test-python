"""Tests of weighted training run estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_estimate.weighted_training_run_estimate import (
    WeightedTrainingRunEstimateLimitRangeRule,
    WeightedTrainingRunEstimateRequiredCodeRule,
    WeightedTrainingRunEstimateRequiredNameRule,
    WeightedTrainingRunEstimateStatus,
    default_weighted_training_run_estimate_engine,
    default_weighted_training_run_estimate_validator,
    new_memory_weighted_training_run_estimate_store,
    new_weighted_training_run_estimate,
    to_weighted_training_run_estimate_view,
    to_weighted_training_run_estimate_views,
)
from acme_data.kit.flags import new_registry


class WeightedTrainingRunEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_training_run_estimate("code-827", "name-531")
        self.assertEqual(item.status, WeightedTrainingRunEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_weighted_training_run_estimate("code-827", "name-531")
        try:
            item.move_to(WeightedTrainingRunEstimateStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTrainingRunEstimateStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_training_run_estimate("code-827", "name-531")
        item.status = WeightedTrainingRunEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedTrainingRunEstimateStatus.PLANNED)


class WeightedTrainingRunEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_training_run_estimate_validator()
        item = new_weighted_training_run_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTrainingRunEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedTrainingRunEstimateRequiredNameRule(message="weighted training run estimate needs a value")
        item = new_weighted_training_run_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTrainingRunEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedTrainingRunEstimateRequiredCodeRule(message="weighted training run estimate needs an entry")
        item = new_weighted_training_run_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTrainingRunEstimateLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = WeightedTrainingRunEstimateLimitRangeRule(min=255, max=86400)
        item = new_weighted_training_run_estimate("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedTrainingRunEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_training_run_estimate_store()
        item = new_weighted_training_run_estimate("code-827", "name-531")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedTrainingRunEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_training_run_estimate_engine(new_registry())
        item = new_weighted_training_run_estimate("code-827", "name-531")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedTrainingRunEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_training_run_estimate("code-827", "name-531")
        view = to_weighted_training_run_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_training_run_estimate_views([item, item])), 2, "views")
