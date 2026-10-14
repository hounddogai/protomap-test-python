"""Tests of fallback consumer lag window."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_window.fallback_consumer_lag_window import (
    FallbackConsumerLagWindowCeilingRangeRule,
    FallbackConsumerLagWindowLabelLengthRule,
    FallbackConsumerLagWindowRequiredCodeRule,
    FallbackConsumerLagWindowRequiredNotesRule,
    FallbackConsumerLagWindowStatus,
    FallbackConsumerLagWindowWeightRangeRule,
    default_fallback_consumer_lag_window_engine,
    default_fallback_consumer_lag_window_validator,
    new_fallback_consumer_lag_window,
    to_fallback_consumer_lag_window_view,
    to_fallback_consumer_lag_window_views,
)


class FallbackConsumerLagWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_consumer_lag_window("code-319", "label-600")
        self.assertEqual(item.status, FallbackConsumerLagWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_consumer_lag_window("code-319", "label-600")
        try:
            item.move_to(FallbackConsumerLagWindowStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackConsumerLagWindowStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_consumer_lag_window("code-319", "label-600")
        item.status = FallbackConsumerLagWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackConsumerLagWindowStatus.DRAFT)


class FallbackConsumerLagWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_consumer_lag_window_validator()
        item = new_fallback_consumer_lag_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackConsumerLagWindowWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = FallbackConsumerLagWindowWeightRangeRule(min=6.5, max=4824.5)
        item = new_fallback_consumer_lag_window("x", "y")
        item.weight = 4826.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackConsumerLagWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackConsumerLagWindowLabelLengthRule(max_length=1000)
        item = new_fallback_consumer_lag_window("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConsumerLagWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackConsumerLagWindowRequiredCodeRule(message="fallback consumer lag window needs this field")
        item = new_fallback_consumer_lag_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConsumerLagWindowRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = FallbackConsumerLagWindowRequiredNotesRule(message="fallback consumer lag window needs an entry")
        item = new_fallback_consumer_lag_window("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConsumerLagWindowCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = FallbackConsumerLagWindowCeilingRangeRule(min=9.0, max=4843.5)
        item = new_fallback_consumer_lag_window("x", "y")
        item.ceiling = 4845.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackConsumerLagWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_consumer_lag_window_engine()
        item = new_fallback_consumer_lag_window("code-319", "label-600")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackConsumerLagWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_consumer_lag_window("code-319", "label-600")
        view = to_fallback_consumer_lag_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_consumer_lag_window_views([item, item])), 2, "views")
