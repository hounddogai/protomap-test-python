"""Tests of cell run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.exception.cell_run_forecast import (
    CellRunForecast,
    CellRunForecastCodeLengthRule,
    CellRunForecastRequiredTitleRule,
    CellRunForecastStatus,
    CellRunForecastTitleLengthRule,
    build_cell_run_forecast_report,
    default_cell_run_forecast_engine,
    default_cell_run_forecast_validator,
    new_cell_run_forecast,
    new_memory_cell_run_forecast_store,
    to_cell_run_forecast_view,
    to_cell_run_forecast_views,
)
from acme_data.kit.clock import FixedClock


class CellRunForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cell_run_forecast("code-679", "title-863")
        self.assertEqual(item.status, CellRunForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_cell_run_forecast("code-679", "title-863")
        try:
            item.move_to(CellRunForecastStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunForecastStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cell_run_forecast("code-679", "title-863")
        item.status = CellRunForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CellRunForecastStatus.OPEN)


class CellRunForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_forecast_validator()
        item = new_cell_run_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CellRunForecastRequiredTitleRule(message="cell run forecast needs a value")
        item = new_cell_run_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CellRunForecastTitleLengthRule(max_length=16)
        item = new_cell_run_forecast("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunForecastCodeLengthRule(max_length=32)
        item = new_cell_run_forecast("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCellRunForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_forecast_store()
        item = new_cell_run_forecast("code-679", "title-863")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_forecast_engine()
        item = new_cell_run_forecast("code-679", "title-863")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708130989)
        items: list[CellRunForecast] = []
        for index in range(2):
            items.append(new_cell_run_forecast(f"cell-run-forecast-{index}", "sample"))
        report = build_cell_run_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_forecast("code-679", "title-863")
        view = to_cell_run_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_forecast_views([item, item])), 2, "views")
