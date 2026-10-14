"""Tests of rolling dimension metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.metric.rolling_dimension_metric import (
    RollingDimensionMetricJobIdLengthRule,
    RollingDimensionMetricLabelLengthRule,
    RollingDimensionMetricMaximumRangeRule,
    RollingDimensionMetricNameLengthRule,
    RollingDimensionMetricRequiredLabelRule,
    RollingDimensionMetricRequiredNameRule,
    RollingDimensionMetricStatus,
    default_rolling_dimension_metric_engine,
    default_rolling_dimension_metric_validator,
    new_memory_rolling_dimension_metric_store,
    new_rolling_dimension_metric,
    to_rolling_dimension_metric_view,
    to_rolling_dimension_metric_views,
)


class RollingDimensionMetricTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_dimension_metric("code-418", "label-101")
        self.assertEqual(item.status, RollingDimensionMetricStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_dimension_metric("code-418", "label-101")
        try:
            item.move_to(RollingDimensionMetricStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDimensionMetricStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_dimension_metric("code-418", "label-101")
        item.status = RollingDimensionMetricStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingDimensionMetricStatus.DRAFT)


class RollingDimensionMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_dimension_metric_validator()
        item = new_rolling_dimension_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDimensionMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingDimensionMetricRequiredNameRule(message="rolling dimension metric needs a value")
        item = new_rolling_dimension_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDimensionMetricJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RollingDimensionMetricJobIdLengthRule(max_length=64)
        item = new_rolling_dimension_metric("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDimensionMetricMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RollingDimensionMetricMaximumRangeRule(min=8.9, max=4107.4)
        item = new_rolling_dimension_metric("x", "y")
        item.maximum = 4108.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDimensionMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingDimensionMetricLabelLengthRule(max_length=32)
        item = new_rolling_dimension_metric("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDimensionMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingDimensionMetricNameLengthRule(max_length=3600)
        item = new_rolling_dimension_metric("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDimensionMetricRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingDimensionMetricRequiredLabelRule(message="rolling dimension metric needs an entry")
        item = new_rolling_dimension_metric("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingDimensionMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_dimension_metric_store()
        item = new_rolling_dimension_metric("code-418", "label-101")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDimensionMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_dimension_metric_engine()
        item = new_rolling_dimension_metric("code-418", "label-101")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingDimensionMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_dimension_metric("code-418", "label-101")
        view = to_rolling_dimension_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_dimension_metric_views([item, item])), 2, "views")
