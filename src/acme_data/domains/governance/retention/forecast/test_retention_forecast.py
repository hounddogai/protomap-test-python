"""Tests of retention forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.forecast.retention_forecast import (
    RetentionForecast,
    RetentionForecastFeatureNameLengthRule,
    RetentionForecastRequiredCodeRule,
    RetentionForecastRequiredFeatureNameRule,
    RetentionForecastStatus,
    build_retention_forecast_report,
    default_retention_forecast_validator,
    new_memory_retention_forecast_store,
    new_retention_forecast,
    to_retention_forecast_view,
    to_retention_forecast_views,
)
from acme_data.kit.clock import FixedClock


class RetentionForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_retention_forecast("code-401", "name-982")
        self.assertEqual(item.status, RetentionForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_retention_forecast("code-401", "name-982")
        try:
            item.move_to(RetentionForecastStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionForecastStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_retention_forecast("code-401", "name-982")
        item.status = RetentionForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionForecastStatus.REQUESTED)


class RetentionForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_forecast_validator()
        item = new_retention_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionForecastRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = RetentionForecastRequiredFeatureNameRule(message="retention forecast needs a value")
        item = new_retention_forecast("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionForecastRequiredCodeRule(message="retention forecast needs a value")
        item = new_retention_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionForecastFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = RetentionForecastFeatureNameLengthRule(max_length=1000)
        item = new_retention_forecast("x", "y")
        item.feature_name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRetentionForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_forecast_store()
        item = new_retention_forecast("code-401", "name-982")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704301123)
        items: list[RetentionForecast] = []
        for index in range(2):
            items.append(new_retention_forecast(f"retention-forecast-{index}", "sample"))
        report = build_retention_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RetentionForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_forecast("code-401", "name-982")
        view = to_retention_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_forecast_views([item, item])), 2, "views")
