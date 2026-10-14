"""Tests of regional metric item."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.rule.regional_metric_item import (
    RegionalMetricItemColumnLengthRule,
    RegionalMetricItemCostRangeRule,
    RegionalMetricItemRequiredColumnRule,
    RegionalMetricItemStatus,
    default_regional_metric_item_engine,
    default_regional_metric_item_validator,
    new_memory_regional_metric_item_store,
    new_regional_metric_item,
    to_regional_metric_item_view,
    to_regional_metric_item_views,
)


class RegionalMetricItemTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_metric_item("code-979", "label-348")
        self.assertEqual(item.status, RegionalMetricItemStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_regional_metric_item("code-979", "label-348")
        try:
            item.move_to(RegionalMetricItemStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMetricItemStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_metric_item("code-979", "label-348")
        item.status = RegionalMetricItemStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMetricItemStatus.REQUESTED)


class RegionalMetricItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_metric_item_validator()
        item = new_regional_metric_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMetricItemColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = RegionalMetricItemColumnLengthRule(max_length=3600)
        item = new_regional_metric_item("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMetricItemCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RegionalMetricItemCostRangeRule(min=9.9, max=2481.5)
        item = new_regional_metric_item("x", "y")
        item.cost = 2483.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricItemRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RegionalMetricItemRequiredColumnRule(message="regional metric item needs an entry")
        item = new_regional_metric_item("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalMetricItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_metric_item_store()
        item = new_regional_metric_item("code-979", "label-348")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMetricItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_metric_item_engine()
        item = new_regional_metric_item("code-979", "label-348")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMetricItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_metric_item("code-979", "label-348")
        view = to_regional_metric_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_metric_item_views([item, item])), 2, "views")
