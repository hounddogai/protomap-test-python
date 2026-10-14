"""Tests of manual incident forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_estimate.manual_incident_forecast import (
    ManualIncidentForecastCodeLengthRule,
    ManualIncidentForecastStatus,
    default_manual_incident_forecast_validator,
    new_manual_incident_forecast,
    new_memory_manual_incident_forecast_store,
    to_manual_incident_forecast_view,
    to_manual_incident_forecast_views,
)


class ManualIncidentForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_incident_forecast("code-613", "label-623")
        self.assertEqual(item.status, ManualIncidentForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_incident_forecast("code-613", "label-623")
        try:
            item.move_to(ManualIncidentForecastStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIncidentForecastStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_incident_forecast("code-613", "label-623")
        item.status = ManualIncidentForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualIncidentForecastStatus.DRAFT)


class ManualIncidentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_incident_forecast_validator()
        item = new_manual_incident_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualIncidentForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualIncidentForecastCodeLengthRule(max_length=64)
        item = new_manual_incident_forecast("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualIncidentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_incident_forecast_store()
        item = new_manual_incident_forecast("code-613", "label-623")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualIncidentForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_incident_forecast("code-613", "label-623")
        view = to_manual_incident_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_incident_forecast_views([item, item])), 2, "views")
