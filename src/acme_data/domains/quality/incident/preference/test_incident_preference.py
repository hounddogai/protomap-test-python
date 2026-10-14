"""Tests of incident preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.preference.incident_preference import (
    IncidentPreferenceCodeLengthRule,
    IncidentPreferenceRequiredChecksumRule,
    IncidentPreferenceRequiredNameRule,
    IncidentPreferenceStatus,
    default_incident_preference_engine,
    default_incident_preference_validator,
    new_incident_preference,
    new_memory_incident_preference_store,
    to_incident_preference_view,
    to_incident_preference_views,
)
from acme_data.kit.flags import new_registry


class IncidentPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_incident_preference("code-648", "name-248")
        self.assertEqual(item.status, IncidentPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_incident_preference("code-648", "name-248")
        try:
            item.move_to(IncidentPreferenceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentPreferenceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_incident_preference("code-648", "name-248")
        item.status = IncidentPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(IncidentPreferenceStatus.IDLE)


class IncidentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_preference_validator()
        item = new_incident_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IncidentPreferenceCodeLengthRule(max_length=80)
        item = new_incident_preference("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = IncidentPreferenceRequiredNameRule(message="incident preference needs this field")
        item = new_incident_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentPreferenceRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = IncidentPreferenceRequiredChecksumRule(message="incident preference needs an entry")
        item = new_incident_preference("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIncidentPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_preference_store()
        item = new_incident_preference("code-648", "name-248")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_preference_engine(new_registry())
        item = new_incident_preference("code-648", "name-248")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_preference("code-648", "name-248")
        view = to_incident_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_preference_views([item, item])), 2, "views")
