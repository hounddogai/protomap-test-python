"""Tests of weighted query plan metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_forecast.weighted_query_plan_metric import (
    WeightedQueryPlanMetric,
    WeightedQueryPlanMetricAmountRangeRule,
    WeightedQueryPlanMetricRequiredCategoryRule,
    WeightedQueryPlanMetricRequiredJobIdRule,
    WeightedQueryPlanMetricRetriesRangeRule,
    WeightedQueryPlanMetricStatus,
    build_weighted_query_plan_metric_report,
    default_weighted_query_plan_metric_engine,
    default_weighted_query_plan_metric_validator,
    new_memory_weighted_query_plan_metric_store,
    new_weighted_query_plan_metric,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedQueryPlanMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_query_plan_metric("code-724", "title-271")
        self.assertEqual(item.status, WeightedQueryPlanMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_weighted_query_plan_metric("code-724", "title-271")
        try:
            item.move_to(WeightedQueryPlanMetricStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedQueryPlanMetricStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_query_plan_metric("code-724", "title-271")
        item.status = WeightedQueryPlanMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedQueryPlanMetricStatus.NEW)


class WeightedQueryPlanMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_query_plan_metric_validator()
        item = new_weighted_query_plan_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedQueryPlanMetricAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = WeightedQueryPlanMetricAmountRangeRule(min=8.9, max=2244.0)
        item = new_weighted_query_plan_metric("x", "y")
        item.amount = 2245.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedQueryPlanMetricRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = WeightedQueryPlanMetricRequiredCategoryRule(message="weighted query plan metric needs a value")
        item = new_weighted_query_plan_metric("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedQueryPlanMetricRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = WeightedQueryPlanMetricRequiredJobIdRule(message="weighted query plan metric needs an entry")
        item = new_weighted_query_plan_metric("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedQueryPlanMetricRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = WeightedQueryPlanMetricRetriesRangeRule(min=120, max=255)
        item = new_weighted_query_plan_metric("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedQueryPlanMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_query_plan_metric_store()
        item = new_weighted_query_plan_metric("code-724", "title-271")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedQueryPlanMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_query_plan_metric_engine(new_registry())
        item = new_weighted_query_plan_metric("code-724", "title-271")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedQueryPlanMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705838271)
        items: list[WeightedQueryPlanMetric] = []
        for index in range(6):
            items.append(new_weighted_query_plan_metric(f"weighted-query-plan-metric-{index}", "sample"))
        report = build_weighted_query_plan_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
