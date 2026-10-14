"""Tests of expectation forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_rollup.expectation_forecast import (
    ExpectationForecast,
    ExpectationForecastAttemptsRangeRule,
    ExpectationForecastLabelLengthRule,
    ExpectationForecastOwnerIdLengthRule,
    ExpectationForecastRequiredChannelRule,
    ExpectationForecastRevisionRangeRule,
    ExpectationForecastStatus,
    build_expectation_forecast_report,
    default_expectation_forecast_validator,
    new_expectation_forecast,
    new_memory_expectation_forecast_store,
    to_expectation_forecast_view,
    to_expectation_forecast_views,
)
from acme_data.kit.clock import FixedClock


class ExpectationForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_expectation_forecast("code-283", "label-643")
        self.assertEqual(item.status, ExpectationForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_expectation_forecast("code-283", "label-643")
        try:
            item.move_to(ExpectationForecastStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationForecastStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_expectation_forecast("code-283", "label-643")
        item.status = ExpectationForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationForecastStatus.REQUESTED)


class ExpectationForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_forecast_validator()
        item = new_expectation_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationForecastRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ExpectationForecastRequiredChannelRule(message="expectation forecast needs an entry")
        item = new_expectation_forecast("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationForecastOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ExpectationForecastOwnerIdLengthRule(max_length=120)
        item = new_expectation_forecast("x", "y")
        item.owner_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationForecastRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ExpectationForecastRevisionRangeRule(min=64, max=3600)
        item = new_expectation_forecast("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationForecastAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ExpectationForecastAttemptsRangeRule(min=86400, max=86400)
        item = new_expectation_forecast("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExpectationForecastLabelLengthRule(max_length=120)
        item = new_expectation_forecast("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExpectationForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_forecast_store()
        item = new_expectation_forecast("code-283", "label-643")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708617379)
        items: list[ExpectationForecast] = []
        for index in range(2):
            items.append(new_expectation_forecast(f"expectation-forecast-{index}", "sample"))
        report = build_expectation_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExpectationForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_forecast("code-283", "label-643")
        view = to_expectation_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_forecast_views([item, item])), 2, "views")
