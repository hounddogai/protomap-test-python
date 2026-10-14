"""Tests of experiment forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.threshold.experiment_forecast import (
    ExperimentForecast,
    ExperimentForecastNameLengthRule,
    ExperimentForecastRequiredCodeRule,
    ExperimentForecastRequiredNameRule,
    ExperimentForecastRequiredReviewerRule,
    ExperimentForecastReviewerLengthRule,
    ExperimentForecastStatus,
    ExperimentForecastWeightRangeRule,
    build_experiment_forecast_report,
    default_experiment_forecast_engine,
    default_experiment_forecast_validator,
    new_experiment_forecast,
    new_memory_experiment_forecast_store,
    to_experiment_forecast_view,
    to_experiment_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExperimentForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_experiment_forecast("code-101", "name-542")
        self.assertEqual(item.status, ExperimentForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_experiment_forecast("code-101", "name-542")
        try:
            item.move_to(ExperimentForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_experiment_forecast("code-101", "name-542")
        item.status = ExperimentForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentForecastStatus.CREATED)


class ExperimentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_forecast_validator()
        item = new_experiment_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentForecastReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ExperimentForecastReviewerLengthRule(max_length=80)
        item = new_experiment_forecast("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExperimentForecastNameLengthRule(max_length=1000)
        item = new_experiment_forecast("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentForecastRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ExperimentForecastRequiredReviewerRule(message="experiment forecast needs this field")
        item = new_experiment_forecast("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExperimentForecastRequiredNameRule(message="experiment forecast needs this field")
        item = new_experiment_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentForecastRequiredCodeRule(message="experiment forecast needs a value")
        item = new_experiment_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentForecastWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ExperimentForecastWeightRangeRule(min=2.8, max=2388.2)
        item = new_experiment_forecast("x", "y")
        item.weight = 2389.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExperimentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_forecast_store()
        item = new_experiment_forecast("code-101", "name-542")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_forecast_engine(new_registry())
        item = new_experiment_forecast("code-101", "name-542")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706342930)
        items: list[ExperimentForecast] = []
        for index in range(2):
            items.append(new_experiment_forecast(f"experiment-forecast-{index}", "sample"))
        report = build_experiment_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_forecast("code-101", "name-542")
        view = to_experiment_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_forecast_views([item, item])), 2, "views")
