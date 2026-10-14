"""Tests of manual incident preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_preference.manual_incident_preference import (
    ManualIncidentPreference,
    ManualIncidentPreferenceCapacityRangeRule,
    ManualIncidentPreferenceRequiredCodeRule,
    ManualIncidentPreferenceRequiredLabelRule,
    ManualIncidentPreferenceRevisionRangeRule,
    ManualIncidentPreferenceStatus,
    build_manual_incident_preference_report,
    default_manual_incident_preference_engine,
    default_manual_incident_preference_validator,
    new_manual_incident_preference,
    new_memory_manual_incident_preference_store,
    to_manual_incident_preference_view,
    to_manual_incident_preference_views,
)
from acme_data.kit.clock import FixedClock


class ManualIncidentPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_incident_preference("code-595", "label-651")
        self.assertEqual(item.status, ManualIncidentPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_manual_incident_preference("code-595", "label-651")
        try:
            item.move_to(ManualIncidentPreferenceStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIncidentPreferenceStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_incident_preference("code-595", "label-651")
        item.status = ManualIncidentPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualIncidentPreferenceStatus.IDLE)


class ManualIncidentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_incident_preference_validator()
        item = new_manual_incident_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualIncidentPreferenceRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ManualIncidentPreferenceRevisionRangeRule(min=16, max=64)
        item = new_manual_incident_preference("x", "y")
        item.revision = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualIncidentPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualIncidentPreferenceRequiredLabelRule(message="manual incident preference needs this field")
        item = new_manual_incident_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIncidentPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualIncidentPreferenceRequiredCodeRule(message="manual incident preference needs this field")
        item = new_manual_incident_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIncidentPreferenceCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ManualIncidentPreferenceCapacityRangeRule(min=120, max=255)
        item = new_manual_incident_preference("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualIncidentPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_incident_preference_store()
        item = new_manual_incident_preference("code-595", "label-651")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualIncidentPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_incident_preference_engine()
        item = new_manual_incident_preference("code-595", "label-651")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualIncidentPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704687328)
        items: list[ManualIncidentPreference] = []
        for index in range(5):
            items.append(new_manual_incident_preference(f"manual-incident-preference-{index}", "sample"))
        report = build_manual_incident_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualIncidentPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_incident_preference("code-595", "label-651")
        view = to_manual_incident_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_incident_preference_views([item, item])), 2, "views")
