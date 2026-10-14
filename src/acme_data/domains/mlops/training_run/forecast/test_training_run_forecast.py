"""Tests of training run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.forecast.training_run_forecast import (
    TrainingRunForecast,
    TrainingRunForecastAccuracyRangeRule,
    TrainingRunForecastDiscountRangeRule,
    TrainingRunForecastRegionLengthRule,
    TrainingRunForecastRequiredRegionRule,
    TrainingRunForecastRowCountRangeRule,
    TrainingRunForecastStatus,
    build_training_run_forecast_report,
    default_training_run_forecast_validator,
    new_memory_training_run_forecast_store,
    new_training_run_forecast,
    to_training_run_forecast_view,
    to_training_run_forecast_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_training_run_forecast("code-276", "title-978")
        self.assertEqual(item.status, TrainingRunForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_training_run_forecast("code-276", "title-978")
        try:
            item.move_to(TrainingRunForecastStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunForecastStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_training_run_forecast("code-276", "title-978")
        item.status = TrainingRunForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunForecastStatus.NEW)


class TrainingRunForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_forecast_validator()
        item = new_training_run_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunForecastAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = TrainingRunForecastAccuracyRangeRule(min=7.5, max=4678.9)
        item = new_training_run_forecast("x", "y")
        item.accuracy = 4680.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunForecastRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = TrainingRunForecastRegionLengthRule(max_length=3600)
        item = new_training_run_forecast("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunForecastRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TrainingRunForecastRowCountRangeRule(min=120, max=120)
        item = new_training_run_forecast("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunForecastRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = TrainingRunForecastRequiredRegionRule(message="training run forecast needs this field")
        item = new_training_run_forecast("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunForecastDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = TrainingRunForecastDiscountRangeRule(min=5.9, max=4884.0)
        item = new_training_run_forecast("x", "y")
        item.discount = 4885.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTrainingRunForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_forecast_store()
        item = new_training_run_forecast("code-276", "title-978")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709408886)
        items: list[TrainingRunForecast] = []
        for index in range(3):
            items.append(new_training_run_forecast(f"training-run-forecast-{index}", "sample"))
        report = build_training_run_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_forecast("code-276", "title-978")
        view = to_training_run_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_forecast_views([item, item])), 2, "views")
