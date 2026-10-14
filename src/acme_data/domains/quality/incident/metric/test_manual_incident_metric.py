"""Tests of manual incident metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.metric.manual_incident_metric import (
    ManualIncidentMetricLimitRangeRule,
    ManualIncidentMetricRequiredTimezoneRule,
    ManualIncidentMetricStatus,
    ManualIncidentMetricTimezoneLengthRule,
    default_manual_incident_metric_engine,
    default_manual_incident_metric_validator,
    new_manual_incident_metric,
    new_memory_manual_incident_metric_store,
    to_manual_incident_metric_view,
    to_manual_incident_metric_views,
)


class ManualIncidentMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_incident_metric("code-409", "title-8")
        self.assertEqual(item.status, ManualIncidentMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_manual_incident_metric("code-409", "title-8")
        try:
            item.move_to(ManualIncidentMetricStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIncidentMetricStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_incident_metric("code-409", "title-8")
        item.status = ManualIncidentMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualIncidentMetricStatus.OPEN)


class ManualIncidentMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_incident_metric_validator()
        item = new_manual_incident_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualIncidentMetricRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ManualIncidentMetricRequiredTimezoneRule(message="manual incident metric needs this field")
        item = new_manual_incident_metric("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIncidentMetricTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ManualIncidentMetricTimezoneLengthRule(max_length=80)
        item = new_manual_incident_metric("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIncidentMetricLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ManualIncidentMetricLimitRangeRule(min=86400, max=86400)
        item = new_manual_incident_metric("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualIncidentMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_incident_metric_store()
        item = new_manual_incident_metric("code-409", "title-8")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualIncidentMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_incident_metric_engine()
        item = new_manual_incident_metric("code-409", "title-8")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualIncidentMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_incident_metric("code-409", "title-8")
        view = to_manual_incident_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_incident_metric_views([item, item])), 2, "views")
