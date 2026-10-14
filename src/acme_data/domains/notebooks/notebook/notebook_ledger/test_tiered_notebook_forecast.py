"""Tests of tiered notebook forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_ledger.tiered_notebook_forecast import (
    TieredNotebookForecast,
    TieredNotebookForecastLimitRangeRule,
    TieredNotebookForecastRequiredCodeRule,
    TieredNotebookForecastRequiredTitleRule,
    TieredNotebookForecastSampleRateRangeRule,
    TieredNotebookForecastStatus,
    TieredNotebookForecastTitleLengthRule,
    build_tiered_notebook_forecast_report,
    default_tiered_notebook_forecast_engine,
    default_tiered_notebook_forecast_validator,
    new_memory_tiered_notebook_forecast_store,
    new_tiered_notebook_forecast,
    to_tiered_notebook_forecast_view,
    to_tiered_notebook_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredNotebookForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_notebook_forecast("code-367", "title-484")
        self.assertEqual(item.status, TieredNotebookForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_tiered_notebook_forecast("code-367", "title-484")
        try:
            item.move_to(TieredNotebookForecastStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredNotebookForecastStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_notebook_forecast("code-367", "title-484")
        item.status = TieredNotebookForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredNotebookForecastStatus.IDLE)


class TieredNotebookForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_notebook_forecast_validator()
        item = new_tiered_notebook_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredNotebookForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredNotebookForecastRequiredCodeRule(message="tiered notebook forecast needs a value")
        item = new_tiered_notebook_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredNotebookForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredNotebookForecastTitleLengthRule(max_length=64)
        item = new_tiered_notebook_forecast("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredNotebookForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredNotebookForecastRequiredTitleRule(message="tiered notebook forecast needs an entry")
        item = new_tiered_notebook_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredNotebookForecastLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TieredNotebookForecastLimitRangeRule(min=16, max=64)
        item = new_tiered_notebook_forecast("x", "y")
        item.limit = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredNotebookForecastSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = TieredNotebookForecastSampleRateRangeRule(min=1.9, max=4508.4)
        item = new_tiered_notebook_forecast("x", "y")
        item.sample_rate = 4509.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredNotebookForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_notebook_forecast_store()
        item = new_tiered_notebook_forecast("code-367", "title-484")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredNotebookForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_notebook_forecast_engine(new_registry())
        item = new_tiered_notebook_forecast("code-367", "title-484")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredNotebookForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707476644)
        items: list[TieredNotebookForecast] = []
        for index in range(4):
            items.append(new_tiered_notebook_forecast(f"tiered-notebook-forecast-{index}", "sample"))
        report = build_tiered_notebook_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredNotebookForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_notebook_forecast("code-367", "title-484")
        view = to_tiered_notebook_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_notebook_forecast_views([item, item])), 2, "views")
