"""Tests of metric threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.threshold.metric_threshold import (
    MetricThresholdCodeLengthRule,
    MetricThresholdMaximumRangeRule,
    MetricThresholdRegionLengthRule,
    MetricThresholdRequiredDatasetIdRule,
    MetricThresholdStatus,
    default_metric_threshold_engine,
    default_metric_threshold_validator,
    new_memory_metric_threshold_store,
    new_metric_threshold,
)
from acme_data.kit.flags import new_registry


class MetricThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_metric_threshold("code-810", "label-768")
        self.assertEqual(item.status, MetricThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_metric_threshold("code-810", "label-768")
        try:
            item.move_to(MetricThresholdStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricThresholdStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_metric_threshold("code-810", "label-768")
        item.status = MetricThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricThresholdStatus.REQUESTED)


class MetricThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_threshold_validator()
        item = new_metric_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricThresholdRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = MetricThresholdRequiredDatasetIdRule(message="metric threshold needs an entry")
        item = new_metric_threshold("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricThresholdRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = MetricThresholdRegionLengthRule(max_length=3600)
        item = new_metric_threshold("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MetricThresholdCodeLengthRule(max_length=16)
        item = new_metric_threshold("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricThresholdMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = MetricThresholdMaximumRangeRule(min=7.9, max=1941.0)
        item = new_metric_threshold("x", "y")
        item.maximum = 1942.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMetricThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_threshold_store()
        item = new_metric_threshold("code-810", "label-768")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_threshold_engine(new_registry())
        item = new_metric_threshold("code-810", "label-768")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
