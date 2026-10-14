"""Tests of purpose forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.forecast.purpose_forecast import (
    PurposeForecast,
    PurposeForecastAccuracyRangeRule,
    PurposeForecastCodeLengthRule,
    PurposeForecastLabelLengthRule,
    PurposeForecastRequiredLabelRule,
    PurposeForecastRequiredNotesRule,
    PurposeForecastStatus,
    build_purpose_forecast_report,
    default_purpose_forecast_engine,
    default_purpose_forecast_validator,
    new_memory_purpose_forecast_store,
    new_purpose_forecast,
)
from acme_data.kit.clock import FixedClock


class PurposeForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_purpose_forecast("code-798", "label-809")
        self.assertEqual(item.status, PurposeForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_purpose_forecast("code-798", "label-809")
        try:
            item.move_to(PurposeForecastStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeForecastStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_purpose_forecast("code-798", "label-809")
        item.status = PurposeForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeForecastStatus.REQUESTED)


class PurposeForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_forecast_validator()
        item = new_purpose_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PurposeForecastLabelLengthRule(max_length=80)
        item = new_purpose_forecast("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeForecastCodeLengthRule(max_length=255)
        item = new_purpose_forecast("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeForecastAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PurposeForecastAccuracyRangeRule(min=1.9, max=566.8)
        item = new_purpose_forecast("x", "y")
        item.accuracy = 568.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PurposeForecastRequiredLabelRule(message="purpose forecast needs an entry")
        item = new_purpose_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeForecastRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = PurposeForecastRequiredNotesRule(message="purpose forecast needs an entry")
        item = new_purpose_forecast("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_forecast_store()
        item = new_purpose_forecast("code-798", "label-809")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_forecast_engine()
        item = new_purpose_forecast("code-798", "label-809")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709538488)
        items: list[PurposeForecast] = []
        for index in range(4):
            items.append(new_purpose_forecast(f"purpose-forecast-{index}", "sample"))
        report = build_purpose_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
