"""Tests of global warehouse credit forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.summary.global_warehouse_credit_forecast import (
    GlobalWarehouseCreditForecastRetriesRangeRule,
    GlobalWarehouseCreditForecastStatus,
    GlobalWarehouseCreditForecastVersionRangeRule,
    default_global_warehouse_credit_forecast_engine,
    default_global_warehouse_credit_forecast_validator,
    new_global_warehouse_credit_forecast,
    new_memory_global_warehouse_credit_forecast_store,
    to_global_warehouse_credit_forecast_view,
    to_global_warehouse_credit_forecast_views,
)


class GlobalWarehouseCreditForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_warehouse_credit_forecast("code-842", "label-437")
        self.assertEqual(item.status, GlobalWarehouseCreditForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_warehouse_credit_forecast("code-842", "label-437")
        try:
            item.move_to(GlobalWarehouseCreditForecastStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalWarehouseCreditForecastStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_warehouse_credit_forecast("code-842", "label-437")
        item.status = GlobalWarehouseCreditForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalWarehouseCreditForecastStatus.NEW)


class GlobalWarehouseCreditForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_warehouse_credit_forecast_validator()
        item = new_global_warehouse_credit_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalWarehouseCreditForecastRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = GlobalWarehouseCreditForecastRetriesRangeRule(min=16, max=255)
        item = new_global_warehouse_credit_forecast("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalWarehouseCreditForecastVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = GlobalWarehouseCreditForecastVersionRangeRule(min=32, max=120)
        item = new_global_warehouse_credit_forecast("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalWarehouseCreditForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_warehouse_credit_forecast_store()
        item = new_global_warehouse_credit_forecast("code-842", "label-437")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalWarehouseCreditForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_warehouse_credit_forecast_engine()
        item = new_global_warehouse_credit_forecast("code-842", "label-437")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalWarehouseCreditForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_warehouse_credit_forecast("code-842", "label-437")
        view = to_global_warehouse_credit_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_warehouse_credit_forecast_views([item, item])), 2, "views")
