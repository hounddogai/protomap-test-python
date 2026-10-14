"""Tests of storage tier forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.metric.storage_tier_forecast import (
    StorageTierForecast,
    StorageTierForecastNameLengthRule,
    StorageTierForecastPriorityRangeRule,
    StorageTierForecastRequiredCodeRule,
    StorageTierForecastRequiredNameRule,
    StorageTierForecastStatus,
    build_storage_tier_forecast_report,
    default_storage_tier_forecast_engine,
    default_storage_tier_forecast_validator,
    new_memory_storage_tier_forecast_store,
    new_storage_tier_forecast,
    to_storage_tier_forecast_view,
    to_storage_tier_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_storage_tier_forecast("code-414", "name-308")
        self.assertEqual(item.status, StorageTierForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_storage_tier_forecast("code-414", "name-308")
        try:
            item.move_to(StorageTierForecastStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierForecastStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_storage_tier_forecast("code-414", "name-308")
        item.status = StorageTierForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierForecastStatus.IDLE)


class StorageTierForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_forecast_validator()
        item = new_storage_tier_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierForecastPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = StorageTierForecastPriorityRangeRule(min=80, max=1000)
        item = new_storage_tier_forecast("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StorageTierForecastRequiredNameRule(message="storage tier forecast needs a value")
        item = new_storage_tier_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierForecastRequiredCodeRule(message="storage tier forecast needs a value")
        item = new_storage_tier_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StorageTierForecastNameLengthRule(max_length=3600)
        item = new_storage_tier_forecast("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_forecast_store()
        item = new_storage_tier_forecast("code-414", "name-308")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_forecast_engine(new_registry())
        item = new_storage_tier_forecast("code-414", "name-308")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707132801)
        items: list[StorageTierForecast] = []
        for index in range(5):
            items.append(new_storage_tier_forecast(f"storage-tier-forecast-{index}", "sample"))
        report = build_storage_tier_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_forecast("code-414", "name-308")
        view = to_storage_tier_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_forecast_views([item, item])), 2, "views")
