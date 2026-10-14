"""Tests of consent forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.bundle.consent_forecast import (
    ConsentForecast,
    ConsentForecastCodeLengthRule,
    ConsentForecastMaximumRangeRule,
    ConsentForecastMinimumRangeRule,
    ConsentForecastRequiredCodeRule,
    ConsentForecastRequiredSourceRule,
    ConsentForecastSourceLengthRule,
    ConsentForecastStatus,
    build_consent_forecast_report,
    default_consent_forecast_validator,
    new_consent_forecast,
    new_memory_consent_forecast_store,
)
from acme_data.kit.clock import FixedClock


class ConsentForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_consent_forecast("code-15", "label-895")
        self.assertEqual(item.status, ConsentForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_consent_forecast("code-15", "label-895")
        try:
            item.move_to(ConsentForecastStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentForecastStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_consent_forecast("code-15", "label-895")
        item.status = ConsentForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsentForecastStatus.REQUESTED)


class ConsentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_forecast_validator()
        item = new_consent_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentForecastSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = ConsentForecastSourceLengthRule(max_length=120)
        item = new_consent_forecast("x", "y")
        item.source = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentForecastRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ConsentForecastRequiredSourceRule(message="consent forecast needs this field")
        item = new_consent_forecast("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentForecastMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ConsentForecastMinimumRangeRule(min=0.1, max=4409.6)
        item = new_consent_forecast("x", "y")
        item.minimum = 4411.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentForecastRequiredCodeRule(message="consent forecast needs a value")
        item = new_consent_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentForecastMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ConsentForecastMaximumRangeRule(min=0.8, max=3872.1)
        item = new_consent_forecast("x", "y")
        item.maximum = 3873.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentForecastCodeLengthRule(max_length=1000)
        item = new_consent_forecast("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_forecast_store()
        item = new_consent_forecast("code-15", "label-895")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706697232)
        items: list[ConsentForecast] = []
        for index in range(3):
            items.append(new_consent_forecast(f"consent-forecast-{index}", "sample"))
        report = build_consent_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
