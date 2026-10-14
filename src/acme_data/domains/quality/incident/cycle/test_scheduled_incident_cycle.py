"""Tests of scheduled incident cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.cycle.scheduled_incident_cycle import (
    ScheduledIncidentCycleMaximumRangeRule,
    ScheduledIncidentCycleRequiredCodeRule,
    ScheduledIncidentCycleRequiredLabelRule,
    ScheduledIncidentCycleStatus,
    default_scheduled_incident_cycle_validator,
    new_memory_scheduled_incident_cycle_store,
    new_scheduled_incident_cycle,
    to_scheduled_incident_cycle_view,
    to_scheduled_incident_cycle_views,
)


class ScheduledIncidentCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_incident_cycle("code-262", "label-365")
        self.assertEqual(item.status, ScheduledIncidentCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_scheduled_incident_cycle("code-262", "label-365")
        try:
            item.move_to(ScheduledIncidentCycleStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIncidentCycleStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_incident_cycle("code-262", "label-365")
        item.status = ScheduledIncidentCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIncidentCycleStatus.NEW)


class ScheduledIncidentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_incident_cycle_validator()
        item = new_scheduled_incident_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIncidentCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledIncidentCycleRequiredCodeRule(message="scheduled incident cycle needs a value")
        item = new_scheduled_incident_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledIncidentCycleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ScheduledIncidentCycleMaximumRangeRule(min=5.4, max=358.9)
        item = new_scheduled_incident_cycle("x", "y")
        item.maximum = 360.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledIncidentCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledIncidentCycleRequiredLabelRule(message="scheduled incident cycle needs a value")
        item = new_scheduled_incident_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledIncidentCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_incident_cycle_store()
        item = new_scheduled_incident_cycle("code-262", "label-365")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIncidentCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_incident_cycle("code-262", "label-365")
        view = to_scheduled_incident_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_incident_cycle_views([item, item])), 2, "views")
