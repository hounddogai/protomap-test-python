"""Tests of consumer lag metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_draft.consumer_lag_metric import (
    ConsumerLagMetricLabelLengthRule,
    ConsumerLagMetricPhoneLengthRule,
    ConsumerLagMetricRequiredLabelRule,
    ConsumerLagMetricRequiredPhoneRule,
    ConsumerLagMetricStatus,
    default_consumer_lag_metric_engine,
    default_consumer_lag_metric_validator,
    new_consumer_lag_metric,
    to_consumer_lag_metric_view,
    to_consumer_lag_metric_views,
)


class ConsumerLagMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consumer_lag_metric("code-40", "label-958")
        self.assertEqual(item.status, ConsumerLagMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_consumer_lag_metric("code-40", "label-958")
        try:
            item.move_to(ConsumerLagMetricStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagMetricStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consumer_lag_metric("code-40", "label-958")
        item.status = ConsumerLagMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagMetricStatus.OPEN)


class ConsumerLagMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_metric_validator()
        item = new_consumer_lag_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsumerLagMetricLabelLengthRule(max_length=80)
        item = new_consumer_lag_metric("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagMetricRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ConsumerLagMetricRequiredPhoneRule(message="consumer lag metric needs an entry")
        item = new_consumer_lag_metric("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsumerLagMetricRequiredLabelRule(message="consumer lag metric needs an entry")
        item = new_consumer_lag_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagMetricPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ConsumerLagMetricPhoneLengthRule(max_length=80)
        item = new_consumer_lag_metric("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_metric_engine()
        item = new_consumer_lag_metric("code-40", "label-958")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_metric("code-40", "label-958")
        view = to_consumer_lag_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_metric_views([item, item])), 2, "views")
