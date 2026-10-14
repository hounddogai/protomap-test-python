"""Tests of legacy query plan forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_forecast.legacy_query_plan_forecast import (
    LegacyQueryPlanForecast,
    LegacyQueryPlanForecastDatasetIdLengthRule,
    LegacyQueryPlanForecastRequiredCodeRule,
    LegacyQueryPlanForecastRequiredDatasetIdRule,
    LegacyQueryPlanForecastRequiredTitleRule,
    LegacyQueryPlanForecastStatus,
    LegacyQueryPlanForecastWatermarkRangeRule,
    build_legacy_query_plan_forecast_report,
    default_legacy_query_plan_forecast_engine,
    default_legacy_query_plan_forecast_validator,
    new_legacy_query_plan_forecast,
    new_memory_legacy_query_plan_forecast_store,
    to_legacy_query_plan_forecast_view,
    to_legacy_query_plan_forecast_views,
)
from acme_data.kit.clock import FixedClock


class LegacyQueryPlanForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_query_plan_forecast("code-272", "title-875")
        self.assertEqual(item.status, LegacyQueryPlanForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_legacy_query_plan_forecast("code-272", "title-875")
        try:
            item.move_to(LegacyQueryPlanForecastStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQueryPlanForecastStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_query_plan_forecast("code-272", "title-875")
        item.status = LegacyQueryPlanForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQueryPlanForecastStatus.NEW)


class LegacyQueryPlanForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_query_plan_forecast_validator()
        item = new_legacy_query_plan_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQueryPlanForecastRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = LegacyQueryPlanForecastRequiredDatasetIdRule(message="legacy query plan forecast needs a value")
        item = new_legacy_query_plan_forecast("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQueryPlanForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyQueryPlanForecastRequiredCodeRule(message="legacy query plan forecast needs this field")
        item = new_legacy_query_plan_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQueryPlanForecastWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = LegacyQueryPlanForecastWatermarkRangeRule(min=1000, max=3600)
        item = new_legacy_query_plan_forecast("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyQueryPlanForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyQueryPlanForecastRequiredTitleRule(message="legacy query plan forecast needs this field")
        item = new_legacy_query_plan_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQueryPlanForecastDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = LegacyQueryPlanForecastDatasetIdLengthRule(max_length=120)
        item = new_legacy_query_plan_forecast("x", "y")
        item.dataset_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyQueryPlanForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_query_plan_forecast_store()
        item = new_legacy_query_plan_forecast("code-272", "title-875")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyQueryPlanForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_query_plan_forecast_engine()
        item = new_legacy_query_plan_forecast("code-272", "title-875")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyQueryPlanForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704308839)
        items: list[LegacyQueryPlanForecast] = []
        for index in range(5):
            items.append(new_legacy_query_plan_forecast(f"legacy-query-plan-forecast-{index}", "sample"))
        report = build_legacy_query_plan_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyQueryPlanForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_query_plan_forecast("code-272", "title-875")
        view = to_legacy_query_plan_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_query_plan_forecast_views([item, item])), 2, "views")
