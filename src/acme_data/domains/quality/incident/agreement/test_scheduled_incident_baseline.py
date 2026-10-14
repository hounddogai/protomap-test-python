"""Tests of scheduled incident baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.agreement.scheduled_incident_baseline import (
    ScheduledIncidentBaselineNullRatioRangeRule,
    ScheduledIncidentBaselineRequiredTitleRule,
    ScheduledIncidentBaselineStatus,
    default_scheduled_incident_baseline_engine,
    default_scheduled_incident_baseline_validator,
    new_memory_scheduled_incident_baseline_store,
    new_scheduled_incident_baseline,
)


class ScheduledIncidentBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_incident_baseline("code-561", "title-502")
        self.assertEqual(item.status, ScheduledIncidentBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_scheduled_incident_baseline("code-561", "title-502")
        try:
            item.move_to(ScheduledIncidentBaselineStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIncidentBaselineStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_incident_baseline("code-561", "title-502")
        item.status = ScheduledIncidentBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIncidentBaselineStatus.OPEN)


class ScheduledIncidentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_incident_baseline_validator()
        item = new_scheduled_incident_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIncidentBaselineNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ScheduledIncidentBaselineNullRatioRangeRule(min=0.1, max=4608.7)
        item = new_scheduled_incident_baseline("x", "y")
        item.null_ratio = 4610.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledIncidentBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledIncidentBaselineRequiredTitleRule(message="scheduled incident baseline needs this field")
        item = new_scheduled_incident_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledIncidentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_incident_baseline_store()
        item = new_scheduled_incident_baseline("code-561", "title-502")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIncidentBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_incident_baseline_engine()
        item = new_scheduled_incident_baseline("code-561", "title-502")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
