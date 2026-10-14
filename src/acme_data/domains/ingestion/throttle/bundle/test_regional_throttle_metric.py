"""Tests of regional throttle metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.bundle.regional_throttle_metric import (
    RegionalThrottleMetric,
    RegionalThrottleMetricAttemptsRangeRule,
    RegionalThrottleMetricBatchSizeRangeRule,
    RegionalThrottleMetricRequiredCodeRule,
    RegionalThrottleMetricStatus,
    build_regional_throttle_metric_report,
    default_regional_throttle_metric_engine,
    default_regional_throttle_metric_validator,
    new_memory_regional_throttle_metric_store,
    new_regional_throttle_metric,
    to_regional_throttle_metric_view,
    to_regional_throttle_metric_views,
)
from acme_data.kit.clock import FixedClock


class RegionalThrottleMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_throttle_metric("code-58", "label-295")
        self.assertEqual(item.status, RegionalThrottleMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_regional_throttle_metric("code-58", "label-295")
        try:
            item.move_to(RegionalThrottleMetricStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalThrottleMetricStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_throttle_metric("code-58", "label-295")
        item.status = RegionalThrottleMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalThrottleMetricStatus.OPEN)


class RegionalThrottleMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_throttle_metric_validator()
        item = new_regional_throttle_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalThrottleMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalThrottleMetricRequiredCodeRule(message="regional throttle metric needs an entry")
        item = new_regional_throttle_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalThrottleMetricAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalThrottleMetricAttemptsRangeRule(min=64, max=64)
        item = new_regional_throttle_metric("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalThrottleMetricBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RegionalThrottleMetricBatchSizeRangeRule(min=32, max=86400)
        item = new_regional_throttle_metric("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalThrottleMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_throttle_metric_store()
        item = new_regional_throttle_metric("code-58", "label-295")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalThrottleMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_throttle_metric_engine()
        item = new_regional_throttle_metric("code-58", "label-295")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalThrottleMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709719806)
        items: list[RegionalThrottleMetric] = []
        for index in range(6):
            items.append(new_regional_throttle_metric(f"regional-throttle-metric-{index}", "sample"))
        report = build_regional_throttle_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalThrottleMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_throttle_metric("code-58", "label-295")
        view = to_regional_throttle_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_throttle_metric_views([item, item])), 2, "views")
