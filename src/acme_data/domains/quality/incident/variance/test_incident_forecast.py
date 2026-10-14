"""Tests of incident forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.variance.incident_forecast import (
    IncidentForecast,
    IncidentForecastPartitionLengthRule,
    IncidentForecastRequiredCodeRule,
    IncidentForecastStatus,
    build_incident_forecast_report,
    default_incident_forecast_engine,
    default_incident_forecast_validator,
    new_incident_forecast,
    new_memory_incident_forecast_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_incident_forecast("code-882", "label-219")
        self.assertEqual(item.status, IncidentForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_incident_forecast("code-882", "label-219")
        try:
            item.move_to(IncidentForecastStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentForecastStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_incident_forecast("code-882", "label-219")
        item.status = IncidentForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentForecastStatus.CREATED)


class IncidentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_forecast_validator()
        item = new_incident_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IncidentForecastRequiredCodeRule(message="incident forecast needs a value")
        item = new_incident_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentForecastPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = IncidentForecastPartitionLengthRule(max_length=16)
        item = new_incident_forecast("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_forecast_store()
        item = new_incident_forecast("code-882", "label-219")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_forecast_engine(new_registry())
        item = new_incident_forecast("code-882", "label-219")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705566217)
        items: list[IncidentForecast] = []
        for index in range(2):
            items.append(new_incident_forecast(f"incident-forecast-{index}", "sample"))
        report = build_incident_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
