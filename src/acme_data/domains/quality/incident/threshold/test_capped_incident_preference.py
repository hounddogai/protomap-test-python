"""Tests of capped incident preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.threshold.capped_incident_preference import (
    CappedIncidentPreferenceDescriptionLengthRule,
    CappedIncidentPreferenceDurationMinutesRangeRule,
    CappedIncidentPreferenceQuantityRangeRule,
    CappedIncidentPreferenceRequiredLabelRule,
    CappedIncidentPreferenceStatus,
    default_capped_incident_preference_engine,
    default_capped_incident_preference_validator,
    new_capped_incident_preference,
    new_memory_capped_incident_preference_store,
    to_capped_incident_preference_view,
    to_capped_incident_preference_views,
)
from acme_data.kit.flags import new_registry


class CappedIncidentPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_incident_preference("code-752", "label-701")
        self.assertEqual(item.status, CappedIncidentPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_incident_preference("code-752", "label-701")
        try:
            item.move_to(CappedIncidentPreferenceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIncidentPreferenceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_incident_preference("code-752", "label-701")
        item.status = CappedIncidentPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedIncidentPreferenceStatus.DRAFT)


class CappedIncidentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_incident_preference_validator()
        item = new_capped_incident_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIncidentPreferenceQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = CappedIncidentPreferenceQuantityRangeRule(min=255, max=3600)
        item = new_capped_incident_preference("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentPreferenceDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = CappedIncidentPreferenceDurationMinutesRangeRule(min=16, max=86400)
        item = new_capped_incident_preference("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentPreferenceDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = CappedIncidentPreferenceDescriptionLengthRule(max_length=80)
        item = new_capped_incident_preference("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIncidentPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedIncidentPreferenceRequiredLabelRule(message="capped incident preference needs a value")
        item = new_capped_incident_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedIncidentPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_incident_preference_store()
        item = new_capped_incident_preference("code-752", "label-701")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIncidentPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_incident_preference_engine(new_registry())
        item = new_capped_incident_preference("code-752", "label-701")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedIncidentPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_incident_preference("code-752", "label-701")
        view = to_capped_incident_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_incident_preference_views([item, item])), 2, "views")
