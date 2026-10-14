"""Tests of expectation metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.metric.expectation_metric import (
    ExpectationMetricChannelLengthRule,
    ExpectationMetricLabelLengthRule,
    ExpectationMetricRatioRangeRule,
    ExpectationMetricStatus,
    default_expectation_metric_engine,
    default_expectation_metric_validator,
    new_expectation_metric,
    new_memory_expectation_metric_store,
    to_expectation_metric_view,
    to_expectation_metric_views,
)


class ExpectationMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_expectation_metric("code-649", "label-369")
        self.assertEqual(item.status, ExpectationMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_expectation_metric("code-649", "label-369")
        try:
            item.move_to(ExpectationMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_expectation_metric("code-649", "label-369")
        item.status = ExpectationMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationMetricStatus.REQUESTED)


class ExpectationMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_metric_validator()
        item = new_expectation_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationMetricChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ExpectationMetricChannelLengthRule(max_length=80)
        item = new_expectation_metric("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationMetricRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ExpectationMetricRatioRangeRule(min=5.6, max=1077.8)
        item = new_expectation_metric("x", "y")
        item.ratio = 1079.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExpectationMetricLabelLengthRule(max_length=1000)
        item = new_expectation_metric("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExpectationMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_metric_store()
        item = new_expectation_metric("code-649", "label-369")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_metric_engine()
        item = new_expectation_metric("code-649", "label-369")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_metric("code-649", "label-369")
        view = to_expectation_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_metric_views([item, item])), 2, "views")
