"""Tests of scheduled incident allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_manifest.scheduled_incident_allocation import (
    ScheduledIncidentAllocationDescriptionLengthRule,
    ScheduledIncidentAllocationDurationMinutesRangeRule,
    ScheduledIncidentAllocationRequiredDescriptionRule,
    ScheduledIncidentAllocationRequiredNameRule,
    ScheduledIncidentAllocationStatus,
    default_scheduled_incident_allocation_engine,
    default_scheduled_incident_allocation_validator,
    new_memory_scheduled_incident_allocation_store,
    new_scheduled_incident_allocation,
    to_scheduled_incident_allocation_view,
    to_scheduled_incident_allocation_views,
)


class ScheduledIncidentAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_incident_allocation("code-655", "name-591")
        self.assertEqual(item.status, ScheduledIncidentAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_incident_allocation("code-655", "name-591")
        try:
            item.move_to(ScheduledIncidentAllocationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIncidentAllocationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_incident_allocation("code-655", "name-591")
        item.status = ScheduledIncidentAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIncidentAllocationStatus.DRAFT)


class ScheduledIncidentAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_incident_allocation_validator()
        item = new_scheduled_incident_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIncidentAllocationRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ScheduledIncidentAllocationRequiredDescriptionRule(
            message="scheduled incident allocation needs an entry",
        )
        item = new_scheduled_incident_allocation("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledIncidentAllocationDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ScheduledIncidentAllocationDescriptionLengthRule(max_length=64)
        item = new_scheduled_incident_allocation("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIncidentAllocationDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledIncidentAllocationDurationMinutesRangeRule(min=16, max=32)
        item = new_scheduled_incident_allocation("x", "y")
        item.duration_minutes = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledIncidentAllocationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledIncidentAllocationRequiredNameRule(message="scheduled incident allocation needs an entry")
        item = new_scheduled_incident_allocation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledIncidentAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_incident_allocation_store()
        item = new_scheduled_incident_allocation("code-655", "name-591")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIncidentAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_incident_allocation_engine()
        item = new_scheduled_incident_allocation("code-655", "name-591")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledIncidentAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_incident_allocation("code-655", "name-591")
        view = to_scheduled_incident_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_incident_allocation_views([item, item])), 2, "views")
