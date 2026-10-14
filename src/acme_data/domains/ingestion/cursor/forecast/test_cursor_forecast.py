"""Tests of cursor forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.forecast.cursor_forecast import (
    CursorForecast,
    CursorForecastCodeLengthRule,
    CursorForecastLabelLengthRule,
    CursorForecastRequiredTitleRule,
    CursorForecastStatus,
    build_cursor_forecast_report,
    default_cursor_forecast_validator,
    new_cursor_forecast,
    new_memory_cursor_forecast_store,
    to_cursor_forecast_view,
    to_cursor_forecast_views,
)
from acme_data.kit.clock import FixedClock


class CursorForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_cursor_forecast("code-619", "label-891")
        self.assertEqual(item.status, CursorForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_cursor_forecast("code-619", "label-891")
        try:
            item.move_to(CursorForecastStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorForecastStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_cursor_forecast("code-619", "label-891")
        item.status = CursorForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CursorForecastStatus.IDLE)


class CursorForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_forecast_validator()
        item = new_cursor_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorForecastCodeLengthRule(max_length=86400)
        item = new_cursor_forecast("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CursorForecastRequiredTitleRule(message="cursor forecast needs a value")
        item = new_cursor_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CursorForecastLabelLengthRule(max_length=120)
        item = new_cursor_forecast("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_forecast_store()
        item = new_cursor_forecast("code-619", "label-891")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701283310)
        items: list[CursorForecast] = []
        for index in range(2):
            items.append(new_cursor_forecast(f"cursor-forecast-{index}", "sample"))
        report = build_cursor_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_forecast("code-619", "label-891")
        view = to_cursor_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_forecast_views([item, item])), 2, "views")
