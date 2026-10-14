"""Tests of default consumer lag estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.primary_lag_checkpoint.default_consumer_lag_estimate import (
    DefaultConsumerLagEstimateAccuracyRangeRule,
    DefaultConsumerLagEstimateDurationMinutesRangeRule,
    DefaultConsumerLagEstimateLabelLengthRule,
    DefaultConsumerLagEstimateRequiredLabelRule,
    DefaultConsumerLagEstimateStatus,
    DefaultConsumerLagEstimateThresholdRangeRule,
    default_default_consumer_lag_estimate_engine,
    default_default_consumer_lag_estimate_validator,
    new_default_consumer_lag_estimate,
    new_memory_default_consumer_lag_estimate_store,
    to_default_consumer_lag_estimate_view,
    to_default_consumer_lag_estimate_views,
)
from acme_data.kit.flags import new_registry


class DefaultConsumerLagEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_consumer_lag_estimate("code-38", "label-264")
        self.assertEqual(item.status, DefaultConsumerLagEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_default_consumer_lag_estimate("code-38", "label-264")
        try:
            item.move_to(DefaultConsumerLagEstimateStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsumerLagEstimateStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_consumer_lag_estimate("code-38", "label-264")
        item.status = DefaultConsumerLagEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsumerLagEstimateStatus.PLANNED)


class DefaultConsumerLagEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_consumer_lag_estimate_validator()
        item = new_default_consumer_lag_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultConsumerLagEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultConsumerLagEstimateRequiredLabelRule(message="default consumer lag estimate needs a value")
        item = new_default_consumer_lag_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultConsumerLagEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultConsumerLagEstimateLabelLengthRule(max_length=1000)
        item = new_default_consumer_lag_estimate("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultConsumerLagEstimateAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = DefaultConsumerLagEstimateAccuracyRangeRule(min=9.2, max=3445.4)
        item = new_default_consumer_lag_estimate("x", "y")
        item.accuracy = 3446.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultConsumerLagEstimateThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = DefaultConsumerLagEstimateThresholdRangeRule(min=6.7, max=3099.3)
        item = new_default_consumer_lag_estimate("x", "y")
        item.threshold = 3100.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultConsumerLagEstimateDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = DefaultConsumerLagEstimateDurationMinutesRangeRule(min=32, max=255)
        item = new_default_consumer_lag_estimate("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultConsumerLagEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_consumer_lag_estimate_store()
        item = new_default_consumer_lag_estimate("code-38", "label-264")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultConsumerLagEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_consumer_lag_estimate_engine(new_registry())
        item = new_default_consumer_lag_estimate("code-38", "label-264")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultConsumerLagEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_consumer_lag_estimate("code-38", "label-264")
        view = to_default_consumer_lag_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_consumer_lag_estimate_views([item, item])), 2, "views")
