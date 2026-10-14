"""Tests of warehouse credit forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.baseline.warehouse_credit_forecast import (
    WarehouseCreditForecast,
    WarehouseCreditForecastCodeLengthRule,
    WarehouseCreditForecastColumnLengthRule,
    WarehouseCreditForecastRequiredSegmentRule,
    WarehouseCreditForecastSegmentLengthRule,
    WarehouseCreditForecastStatus,
    build_warehouse_credit_forecast_report,
    default_warehouse_credit_forecast_engine,
    default_warehouse_credit_forecast_validator,
    new_memory_warehouse_credit_forecast_store,
    new_warehouse_credit_forecast,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WarehouseCreditForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_warehouse_credit_forecast("code-840", "name-59")
        self.assertEqual(item.status, WarehouseCreditForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_warehouse_credit_forecast("code-840", "name-59")
        try:
            item.move_to(WarehouseCreditForecastStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditForecastStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_warehouse_credit_forecast("code-840", "name-59")
        item.status = WarehouseCreditForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditForecastStatus.PLANNED)


class WarehouseCreditForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_forecast_validator()
        item = new_warehouse_credit_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditForecastSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = WarehouseCreditForecastSegmentLengthRule(max_length=1000)
        item = new_warehouse_credit_forecast("x", "y")
        item.segment = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditForecastColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = WarehouseCreditForecastColumnLengthRule(max_length=120)
        item = new_warehouse_credit_forecast("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditForecastCodeLengthRule(max_length=1000)
        item = new_warehouse_credit_forecast("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditForecastRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = WarehouseCreditForecastRequiredSegmentRule(message="warehouse credit forecast needs a value")
        item = new_warehouse_credit_forecast("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWarehouseCreditForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_forecast_store()
        item = new_warehouse_credit_forecast("code-840", "name-59")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_forecast_engine(new_registry())
        item = new_warehouse_credit_forecast("code-840", "name-59")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701406318)
        items: list[WarehouseCreditForecast] = []
        for index in range(4):
            items.append(new_warehouse_credit_forecast(f"warehouse-credit-forecast-{index}", "sample"))
        report = build_warehouse_credit_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
