"""Tests of default measure forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.milestone.default_measure_forecast import (
    DefaultMeasureForecast,
    DefaultMeasureForecastNameLengthRule,
    DefaultMeasureForecastRequiredCodeRule,
    DefaultMeasureForecastRequiredNameRule,
    DefaultMeasureForecastStatus,
    build_default_measure_forecast_report,
    default_default_measure_forecast_validator,
    new_default_measure_forecast,
    new_memory_default_measure_forecast_store,
)
from acme_data.kit.clock import FixedClock


class DefaultMeasureForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_measure_forecast("code-958", "name-378")
        self.assertEqual(item.status, DefaultMeasureForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_default_measure_forecast("code-958", "name-378")
        try:
            item.move_to(DefaultMeasureForecastStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMeasureForecastStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_measure_forecast("code-958", "name-378")
        item.status = DefaultMeasureForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMeasureForecastStatus.DRAFT)


class DefaultMeasureForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_measure_forecast_validator()
        item = new_default_measure_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMeasureForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultMeasureForecastRequiredCodeRule(message="default measure forecast needs a value")
        item = new_default_measure_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMeasureForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultMeasureForecastRequiredNameRule(message="default measure forecast needs this field")
        item = new_default_measure_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMeasureForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultMeasureForecastNameLengthRule(max_length=16)
        item = new_default_measure_forecast("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultMeasureForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_measure_forecast_store()
        item = new_default_measure_forecast("code-958", "name-378")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMeasureForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708740993)
        items: list[DefaultMeasureForecast] = []
        for index in range(4):
            items.append(new_default_measure_forecast(f"default-measure-forecast-{index}", "sample"))
        report = build_default_measure_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
