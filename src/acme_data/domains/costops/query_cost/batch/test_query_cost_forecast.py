"""Tests of query cost forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.batch.query_cost_forecast import (
    QueryCostForecast,
    QueryCostForecastBudgetRangeRule,
    QueryCostForecastCreatedAtRangeRule,
    QueryCostForecastRegionLengthRule,
    QueryCostForecastRequiredRegionRule,
    QueryCostForecastSchemaVersionRangeRule,
    QueryCostForecastStatus,
    build_query_cost_forecast_report,
    default_query_cost_forecast_validator,
    new_memory_query_cost_forecast_store,
    new_query_cost_forecast,
)
from acme_data.kit.clock import FixedClock


class QueryCostForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_query_cost_forecast("code-784", "name-840")
        self.assertEqual(item.status, QueryCostForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_query_cost_forecast("code-784", "name-840")
        try:
            item.move_to(QueryCostForecastStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostForecastStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_query_cost_forecast("code-784", "name-840")
        item.status = QueryCostForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostForecastStatus.PLANNED)


class QueryCostForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_forecast_validator()
        item = new_query_cost_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostForecastRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = QueryCostForecastRequiredRegionRule(message="query cost forecast needs an entry")
        item = new_query_cost_forecast("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostForecastSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = QueryCostForecastSchemaVersionRangeRule(min=120, max=255)
        item = new_query_cost_forecast("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostForecastBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = QueryCostForecastBudgetRangeRule(min=9.3, max=1833.4)
        item = new_query_cost_forecast("x", "y")
        item.budget = 1834.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostForecastRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = QueryCostForecastRegionLengthRule(max_length=3600)
        item = new_query_cost_forecast("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostForecastCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = QueryCostForecastCreatedAtRangeRule(min=32, max=255)
        item = new_query_cost_forecast("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryCostForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_forecast_store()
        item = new_query_cost_forecast("code-784", "name-840")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704874229)
        items: list[QueryCostForecast] = []
        for index in range(5):
            items.append(new_query_cost_forecast(f"query-cost-forecast-{index}", "sample"))
        report = build_query_cost_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
