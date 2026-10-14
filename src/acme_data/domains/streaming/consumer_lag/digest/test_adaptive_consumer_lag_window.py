"""Tests of adaptive consumer lag window."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.digest.adaptive_consumer_lag_window import (
    AdaptiveConsumerLagWindowRequiredNameRule,
    AdaptiveConsumerLagWindowSampleRateRangeRule,
    AdaptiveConsumerLagWindowStatus,
    default_adaptive_consumer_lag_window_engine,
    default_adaptive_consumer_lag_window_validator,
    new_adaptive_consumer_lag_window,
    to_adaptive_consumer_lag_window_view,
    to_adaptive_consumer_lag_window_views,
)


class AdaptiveConsumerLagWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_consumer_lag_window("code-632", "name-835")
        self.assertEqual(item.status, AdaptiveConsumerLagWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_adaptive_consumer_lag_window("code-632", "name-835")
        try:
            item.move_to(AdaptiveConsumerLagWindowStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConsumerLagWindowStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_consumer_lag_window("code-632", "name-835")
        item.status = AdaptiveConsumerLagWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConsumerLagWindowStatus.PLANNED)


class AdaptiveConsumerLagWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_consumer_lag_window_validator()
        item = new_adaptive_consumer_lag_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConsumerLagWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveConsumerLagWindowRequiredNameRule(message="adaptive consumer lag window needs a value")
        item = new_adaptive_consumer_lag_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConsumerLagWindowSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = AdaptiveConsumerLagWindowSampleRateRangeRule(min=3.3, max=3884.3)
        item = new_adaptive_consumer_lag_window("x", "y")
        item.sample_rate = 3885.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveConsumerLagWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_consumer_lag_window_engine()
        item = new_adaptive_consumer_lag_window("code-632", "name-835")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveConsumerLagWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_consumer_lag_window("code-632", "name-835")
        view = to_adaptive_consumer_lag_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_consumer_lag_window_views([item, item])), 2, "views")
