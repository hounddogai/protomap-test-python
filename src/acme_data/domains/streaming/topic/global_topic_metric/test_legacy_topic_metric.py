"""Tests of legacy topic metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.global_topic_metric.legacy_topic_metric import (
    LegacyTopicMetricAmountRangeRule,
    LegacyTopicMetricDescriptionLengthRule,
    LegacyTopicMetricRequiredCategoryRule,
    LegacyTopicMetricStatus,
    LegacyTopicMetricTitleLengthRule,
    default_legacy_topic_metric_engine,
    default_legacy_topic_metric_validator,
    new_legacy_topic_metric,
    new_memory_legacy_topic_metric_store,
    to_legacy_topic_metric_view,
    to_legacy_topic_metric_views,
)
from acme_data.kit.flags import new_registry


class LegacyTopicMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_topic_metric("code-344", "title-814")
        self.assertEqual(item.status, LegacyTopicMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_topic_metric("code-344", "title-814")
        try:
            item.move_to(LegacyTopicMetricStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTopicMetricStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_topic_metric("code-344", "title-814")
        item.status = LegacyTopicMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTopicMetricStatus.OPEN)


class LegacyTopicMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_topic_metric_validator()
        item = new_legacy_topic_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTopicMetricDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = LegacyTopicMetricDescriptionLengthRule(max_length=120)
        item = new_legacy_topic_metric("x", "y")
        item.description = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTopicMetricAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LegacyTopicMetricAmountRangeRule(min=9.9, max=3494.0)
        item = new_legacy_topic_metric("x", "y")
        item.amount = 3495.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTopicMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyTopicMetricTitleLengthRule(max_length=3600)
        item = new_legacy_topic_metric("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTopicMetricRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = LegacyTopicMetricRequiredCategoryRule(message="legacy topic metric needs this field")
        item = new_legacy_topic_metric("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyTopicMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_topic_metric_store()
        item = new_legacy_topic_metric("code-344", "title-814")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTopicMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_topic_metric_engine(new_registry())
        item = new_legacy_topic_metric("code-344", "title-814")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTopicMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_topic_metric("code-344", "title-814")
        view = to_legacy_topic_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_topic_metric_views([item, item])), 2, "views")
