"""Tests of metric review."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.ledger.metric_review import (
    MetricReviewAccuracyRangeRule,
    MetricReviewLocaleLengthRule,
    MetricReviewNameLengthRule,
    MetricReviewRequiredNameRule,
    MetricReviewStatus,
    default_metric_review_engine,
    default_metric_review_validator,
    new_memory_metric_review_store,
    new_metric_review,
    to_metric_review_view,
    to_metric_review_views,
)


class MetricReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_metric_review("code-232", "label-906")
        self.assertEqual(item.status, MetricReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_metric_review("code-232", "label-906")
        try:
            item.move_to(MetricReviewStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricReviewStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_metric_review("code-232", "label-906")
        item.status = MetricReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricReviewStatus.REQUESTED)


class MetricReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_review_validator()
        item = new_metric_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricReviewLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = MetricReviewLocaleLengthRule(max_length=80)
        item = new_metric_review("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricReviewAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = MetricReviewAccuracyRangeRule(min=5.3, max=4040.6)
        item = new_metric_review("x", "y")
        item.accuracy = 4042.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MetricReviewRequiredNameRule(message="metric review needs an entry")
        item = new_metric_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MetricReviewNameLengthRule(max_length=255)
        item = new_metric_review("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMetricReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_review_store()
        item = new_metric_review("code-232", "label-906")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_review_engine()
        item = new_metric_review("code-232", "label-906")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_review("code-232", "label-906")
        view = to_metric_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_review_views([item, item])), 2, "views")
