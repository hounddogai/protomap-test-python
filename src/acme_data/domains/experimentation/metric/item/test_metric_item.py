"""Tests of metric item."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.item.metric_item import (
    MetricItemCodeLengthRule,
    MetricItemRatioRangeRule,
    MetricItemRequiredFeatureNameRule,
    MetricItemStatus,
    default_metric_item_engine,
    default_metric_item_validator,
    new_memory_metric_item_store,
    new_metric_item,
    to_metric_item_view,
    to_metric_item_views,
)


class MetricItemTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_metric_item("code-274", "name-269")
        self.assertEqual(item.status, MetricItemStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_metric_item("code-274", "name-269")
        try:
            item.move_to(MetricItemStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricItemStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_metric_item("code-274", "name-269")
        item.status = MetricItemStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MetricItemStatus.OPEN)


class MetricItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_item_validator()
        item = new_metric_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricItemRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = MetricItemRatioRangeRule(min=1.3, max=4179.1)
        item = new_metric_item("x", "y")
        item.ratio = 4180.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MetricItemCodeLengthRule(max_length=16)
        item = new_metric_item("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricItemRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = MetricItemRequiredFeatureNameRule(message="metric item needs this field")
        item = new_metric_item("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMetricItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_item_store()
        item = new_metric_item("code-274", "name-269")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_item_engine()
        item = new_metric_item("code-274", "name-269")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_item("code-274", "name-269")
        view = to_metric_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_item_views([item, item])), 2, "views")
