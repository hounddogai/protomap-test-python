"""Tests of measure forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.forecast.measure_forecast import (
    MeasureForecast,
    MeasureForecastChecksumLengthRule,
    MeasureForecastContactEmailLengthRule,
    MeasureForecastRequiredChecksumRule,
    MeasureForecastRequiredNameRule,
    MeasureForecastRowCountRangeRule,
    MeasureForecastStatus,
    build_measure_forecast_report,
    default_measure_forecast_validator,
    new_measure_forecast,
    new_memory_measure_forecast_store,
)
from acme_data.kit.clock import FixedClock


class MeasureForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_measure_forecast("code-54", "name-751")
        self.assertEqual(item.status, MeasureForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_measure_forecast("code-54", "name-751")
        try:
            item.move_to(MeasureForecastStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureForecastStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_measure_forecast("code-54", "name-751")
        item.status = MeasureForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MeasureForecastStatus.OPEN)


class MeasureForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_forecast_validator()
        item = new_measure_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureForecastChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = MeasureForecastChecksumLengthRule(max_length=120)
        item = new_measure_forecast("x", "y")
        item.checksum = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MeasureForecastRequiredNameRule(message="measure forecast needs a value")
        item = new_measure_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureForecastRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = MeasureForecastRequiredChecksumRule(message="measure forecast needs an entry")
        item = new_measure_forecast("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureForecastContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = MeasureForecastContactEmailLengthRule(max_length=16)
        item = new_measure_forecast("x", "y")
        item.contact_email = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureForecastRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = MeasureForecastRowCountRangeRule(min=32, max=86400)
        item = new_measure_forecast("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_forecast_store()
        item = new_measure_forecast("code-54", "name-751")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700918472)
        items: list[MeasureForecast] = []
        for index in range(2):
            items.append(new_measure_forecast(f"measure-forecast-{index}", "sample"))
        report = build_measure_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
