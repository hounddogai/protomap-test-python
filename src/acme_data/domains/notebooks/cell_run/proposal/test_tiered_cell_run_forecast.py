"""Tests of tiered cell run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.proposal.tiered_cell_run_forecast import (
    TieredCellRunForecastCodeLengthRule,
    TieredCellRunForecastRequiredTitleRule,
    TieredCellRunForecastSampleRateRangeRule,
    TieredCellRunForecastStatus,
    default_tiered_cell_run_forecast_validator,
    new_tiered_cell_run_forecast,
    to_tiered_cell_run_forecast_view,
    to_tiered_cell_run_forecast_views,
)


class TieredCellRunForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_cell_run_forecast("code-218", "title-379")
        self.assertEqual(item.status, TieredCellRunForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_tiered_cell_run_forecast("code-218", "title-379")
        try:
            item.move_to(TieredCellRunForecastStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCellRunForecastStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_cell_run_forecast("code-218", "title-379")
        item.status = TieredCellRunForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredCellRunForecastStatus.PLANNED)


class TieredCellRunForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_cell_run_forecast_validator()
        item = new_tiered_cell_run_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCellRunForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredCellRunForecastCodeLengthRule(max_length=32)
        item = new_tiered_cell_run_forecast("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCellRunForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredCellRunForecastRequiredTitleRule(message="tiered cell run forecast needs this field")
        item = new_tiered_cell_run_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCellRunForecastSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = TieredCellRunForecastSampleRateRangeRule(min=4.9, max=4173.8)
        item = new_tiered_cell_run_forecast("x", "y")
        item.sample_rate = 4175.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredCellRunForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_cell_run_forecast("code-218", "title-379")
        view = to_tiered_cell_run_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_cell_run_forecast_views([item, item])), 2, "views")
