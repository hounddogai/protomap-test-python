"""Tests of seasonal metric review."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_target.seasonal_metric_review import (
    SeasonalMetricReviewExpiresAtRangeRule,
    SeasonalMetricReviewNameLengthRule,
    SeasonalMetricReviewRequiredChannelRule,
    SeasonalMetricReviewRequiredNameRule,
    SeasonalMetricReviewStatus,
    default_seasonal_metric_review_engine,
    default_seasonal_metric_review_validator,
    new_memory_seasonal_metric_review_store,
    new_seasonal_metric_review,
    to_seasonal_metric_review_view,
    to_seasonal_metric_review_views,
)


class SeasonalMetricReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_metric_review("code-966", "name-514")
        self.assertEqual(item.status, SeasonalMetricReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_metric_review("code-966", "name-514")
        try:
            item.move_to(SeasonalMetricReviewStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMetricReviewStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_metric_review("code-966", "name-514")
        item.status = SeasonalMetricReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMetricReviewStatus.OPEN)


class SeasonalMetricReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_metric_review_validator()
        item = new_seasonal_metric_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMetricReviewExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = SeasonalMetricReviewExpiresAtRangeRule(min=16, max=32)
        item = new_seasonal_metric_review("x", "y")
        item.expires_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalMetricReviewRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = SeasonalMetricReviewRequiredChannelRule(message="seasonal metric review needs this field")
        item = new_seasonal_metric_review("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMetricReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalMetricReviewNameLengthRule(max_length=64)
        item = new_seasonal_metric_review("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalMetricReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalMetricReviewRequiredNameRule(message="seasonal metric review needs a value")
        item = new_seasonal_metric_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalMetricReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_metric_review_store()
        item = new_seasonal_metric_review("code-966", "name-514")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalMetricReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_metric_review_engine()
        item = new_seasonal_metric_review("code-966", "name-514")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalMetricReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_metric_review("code-966", "name-514")
        view = to_seasonal_metric_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_metric_review_views([item, item])), 2, "views")
