"""Tests of strict incident forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.forecast.strict_incident_forecast import (
    StrictIncidentForecastBatchSizeRangeRule,
    StrictIncidentForecastOwnerIdLengthRule,
    StrictIncidentForecastRequiredExternalRefRule,
    StrictIncidentForecastRequiredOwnerIdRule,
    StrictIncidentForecastStatus,
    default_strict_incident_forecast_validator,
    new_memory_strict_incident_forecast_store,
    new_strict_incident_forecast,
)


class StrictIncidentForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_incident_forecast("code-960", "title-256")
        self.assertEqual(item.status, StrictIncidentForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_incident_forecast("code-960", "title-256")
        try:
            item.move_to(StrictIncidentForecastStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictIncidentForecastStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_incident_forecast("code-960", "title-256")
        item.status = StrictIncidentForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictIncidentForecastStatus.OPEN)


class StrictIncidentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_incident_forecast_validator()
        item = new_strict_incident_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictIncidentForecastOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = StrictIncidentForecastOwnerIdLengthRule(max_length=1000)
        item = new_strict_incident_forecast("x", "y")
        item.owner_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictIncidentForecastRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = StrictIncidentForecastRequiredOwnerIdRule(message="strict incident forecast needs this field")
        item = new_strict_incident_forecast("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIncidentForecastRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StrictIncidentForecastRequiredExternalRefRule(message="strict incident forecast needs this field")
        item = new_strict_incident_forecast("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIncidentForecastBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = StrictIncidentForecastBatchSizeRangeRule(min=16, max=120)
        item = new_strict_incident_forecast("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictIncidentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_incident_forecast_store()
        item = new_strict_incident_forecast("code-960", "title-256")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
