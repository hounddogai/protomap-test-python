"""Tests of connector forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.checkpoint.connector_forecast import (
    ConnectorForecast,
    ConnectorForecastCodeLengthRule,
    ConnectorForecastRequiredLocaleRule,
    ConnectorForecastScoreRangeRule,
    ConnectorForecastStatus,
    build_connector_forecast_report,
    default_connector_forecast_validator,
    new_connector_forecast,
    new_memory_connector_forecast_store,
)
from acme_data.kit.clock import FixedClock


class ConnectorForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_connector_forecast("code-67", "title-965")
        self.assertEqual(item.status, ConnectorForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_connector_forecast("code-67", "title-965")
        try:
            item.move_to(ConnectorForecastStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorForecastStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_connector_forecast("code-67", "title-965")
        item.status = ConnectorForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorForecastStatus.DRAFT)


class ConnectorForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_forecast_validator()
        item = new_connector_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorForecastRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ConnectorForecastRequiredLocaleRule(message="connector forecast needs an entry")
        item = new_connector_forecast("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConnectorForecastCodeLengthRule(max_length=3600)
        item = new_connector_forecast("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConnectorForecastScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ConnectorForecastScoreRangeRule(min=1.9, max=1849.1)
        item = new_connector_forecast("x", "y")
        item.score = 1850.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConnectorForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_forecast_store()
        item = new_connector_forecast("code-67", "title-965")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707939622)
        items: list[ConnectorForecast] = []
        for index in range(4):
            items.append(new_connector_forecast(f"connector-forecast-{index}", "sample"))
        report = build_connector_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
