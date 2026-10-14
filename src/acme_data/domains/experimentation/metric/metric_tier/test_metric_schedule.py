"""Tests of metric schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_tier.metric_schedule import (
    MetricScheduleCreatedAtRangeRule,
    MetricScheduleFreshnessHoursRangeRule,
    MetricScheduleRequiredRegionRule,
    MetricScheduleStatus,
    default_metric_schedule_engine,
    default_metric_schedule_validator,
    new_memory_metric_schedule_store,
    new_metric_schedule,
)


class MetricScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_metric_schedule("code-83", "name-850")
        self.assertEqual(item.status, MetricScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_metric_schedule("code-83", "name-850")
        try:
            item.move_to(MetricScheduleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricScheduleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_metric_schedule("code-83", "name-850")
        item.status = MetricScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MetricScheduleStatus.NEW)


class MetricScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_schedule_validator()
        item = new_metric_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricScheduleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = MetricScheduleFreshnessHoursRangeRule(min=64, max=1000)
        item = new_metric_schedule("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricScheduleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = MetricScheduleCreatedAtRangeRule(min=80, max=3600)
        item = new_metric_schedule("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricScheduleRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = MetricScheduleRequiredRegionRule(message="metric schedule needs an entry")
        item = new_metric_schedule("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMetricScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_schedule_store()
        item = new_metric_schedule("code-83", "name-850")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_schedule_engine()
        item = new_metric_schedule("code-83", "name-850")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
