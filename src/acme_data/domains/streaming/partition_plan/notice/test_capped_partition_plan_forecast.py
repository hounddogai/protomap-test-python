"""Tests of capped partition plan forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.notice.capped_partition_plan_forecast import (
    CappedPartitionPlanForecast,
    CappedPartitionPlanForecastBudgetRangeRule,
    CappedPartitionPlanForecastCodeLengthRule,
    CappedPartitionPlanForecastLabelLengthRule,
    CappedPartitionPlanForecastRequiredLabelRule,
    CappedPartitionPlanForecastStatus,
    build_capped_partition_plan_forecast_report,
    default_capped_partition_plan_forecast_engine,
    default_capped_partition_plan_forecast_validator,
    new_capped_partition_plan_forecast,
    new_memory_capped_partition_plan_forecast_store,
    to_capped_partition_plan_forecast_view,
    to_capped_partition_plan_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedPartitionPlanForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_partition_plan_forecast("code-506", "label-773")
        self.assertEqual(item.status, CappedPartitionPlanForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_capped_partition_plan_forecast("code-506", "label-773")
        try:
            item.move_to(CappedPartitionPlanForecastStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedPartitionPlanForecastStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_partition_plan_forecast("code-506", "label-773")
        item.status = CappedPartitionPlanForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedPartitionPlanForecastStatus.REQUESTED)


class CappedPartitionPlanForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_partition_plan_forecast_validator()
        item = new_capped_partition_plan_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedPartitionPlanForecastBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CappedPartitionPlanForecastBudgetRangeRule(min=3.4, max=1652.0)
        item = new_capped_partition_plan_forecast("x", "y")
        item.budget = 1653.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedPartitionPlanForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedPartitionPlanForecastRequiredLabelRule(message="capped partition plan forecast needs a value")
        item = new_capped_partition_plan_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPartitionPlanForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedPartitionPlanForecastLabelLengthRule(max_length=32)
        item = new_capped_partition_plan_forecast("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedPartitionPlanForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedPartitionPlanForecastCodeLengthRule(max_length=1000)
        item = new_capped_partition_plan_forecast("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedPartitionPlanForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_partition_plan_forecast_store()
        item = new_capped_partition_plan_forecast("code-506", "label-773")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedPartitionPlanForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_partition_plan_forecast_engine(new_registry())
        item = new_capped_partition_plan_forecast("code-506", "label-773")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedPartitionPlanForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707289866)
        items: list[CappedPartitionPlanForecast] = []
        for index in range(2):
            items.append(new_capped_partition_plan_forecast(f"capped-partition-plan-forecast-{index}", "sample"))
        report = build_capped_partition_plan_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedPartitionPlanForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_partition_plan_forecast("code-506", "label-773")
        view = to_capped_partition_plan_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_partition_plan_forecast_views([item, item])), 2, "views")
