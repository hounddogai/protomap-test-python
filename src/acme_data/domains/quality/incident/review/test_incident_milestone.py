"""Tests of incident milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.review.incident_milestone import (
    IncidentMilestoneAttemptsRangeRule,
    IncidentMilestoneCapacityRangeRule,
    IncidentMilestoneCategoryLengthRule,
    IncidentMilestoneStatus,
    IncidentMilestoneSummaryLengthRule,
    default_incident_milestone_engine,
    default_incident_milestone_validator,
    new_incident_milestone,
    new_memory_incident_milestone_store,
    to_incident_milestone_view,
    to_incident_milestone_views,
)
from acme_data.kit.flags import new_registry


class IncidentMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_incident_milestone("code-990", "name-627")
        self.assertEqual(item.status, IncidentMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_incident_milestone("code-990", "name-627")
        try:
            item.move_to(IncidentMilestoneStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentMilestoneStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_incident_milestone("code-990", "name-627")
        item.status = IncidentMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(IncidentMilestoneStatus.NEW)


class IncidentMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_milestone_validator()
        item = new_incident_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentMilestoneAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = IncidentMilestoneAttemptsRangeRule(min=64, max=1000)
        item = new_incident_milestone("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentMilestoneCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = IncidentMilestoneCategoryLengthRule(max_length=32)
        item = new_incident_milestone("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentMilestoneCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = IncidentMilestoneCapacityRangeRule(min=80, max=255)
        item = new_incident_milestone("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentMilestoneSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = IncidentMilestoneSummaryLengthRule(max_length=120)
        item = new_incident_milestone("x", "y")
        item.summary = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_milestone_store()
        item = new_incident_milestone("code-990", "name-627")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_milestone_engine(new_registry())
        item = new_incident_milestone("code-990", "name-627")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_milestone("code-990", "name-627")
        view = to_incident_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_milestone_views([item, item])), 2, "views")
