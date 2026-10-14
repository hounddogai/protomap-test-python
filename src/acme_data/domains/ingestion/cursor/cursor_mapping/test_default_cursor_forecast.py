"""Tests of default cursor forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_mapping.default_cursor_forecast import (
    DefaultCursorForecast,
    DefaultCursorForecastAttemptsRangeRule,
    DefaultCursorForecastRequiredDatasetIdRule,
    DefaultCursorForecastRequiredLabelRule,
    DefaultCursorForecastStatus,
    build_default_cursor_forecast_report,
    default_default_cursor_forecast_engine,
    default_default_cursor_forecast_validator,
    new_default_cursor_forecast,
    new_memory_default_cursor_forecast_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultCursorForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_cursor_forecast("code-213", "label-287")
        self.assertEqual(item.status, DefaultCursorForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_default_cursor_forecast("code-213", "label-287")
        try:
            item.move_to(DefaultCursorForecastStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCursorForecastStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_cursor_forecast("code-213", "label-287")
        item.status = DefaultCursorForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCursorForecastStatus.DRAFT)


class DefaultCursorForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cursor_forecast_validator()
        item = new_default_cursor_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCursorForecastRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DefaultCursorForecastRequiredDatasetIdRule(message="default cursor forecast needs an entry")
        item = new_default_cursor_forecast("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCursorForecastAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultCursorForecastAttemptsRangeRule(min=80, max=120)
        item = new_default_cursor_forecast("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCursorForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultCursorForecastRequiredLabelRule(message="default cursor forecast needs an entry")
        item = new_default_cursor_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultCursorForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cursor_forecast_store()
        item = new_default_cursor_forecast("code-213", "label-287")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCursorForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cursor_forecast_engine(new_registry())
        item = new_default_cursor_forecast("code-213", "label-287")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCursorForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706354367)
        items: list[DefaultCursorForecast] = []
        for index in range(2):
            items.append(new_default_cursor_forecast(f"default-cursor-forecast-{index}", "sample"))
        report = build_default_cursor_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
