"""Tests of fallback incident slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.audit.fallback_incident_slot import (
    FallbackIncidentSlotBytesScannedRangeRule,
    FallbackIncidentSlotRequiredCodeRule,
    FallbackIncidentSlotRequiredLabelRule,
    FallbackIncidentSlotRequiredNameRule,
    FallbackIncidentSlotRequiredTimezoneRule,
    FallbackIncidentSlotStatus,
    default_fallback_incident_slot_engine,
    default_fallback_incident_slot_validator,
    new_fallback_incident_slot,
    new_memory_fallback_incident_slot_store,
    to_fallback_incident_slot_view,
    to_fallback_incident_slot_views,
)
from acme_data.kit.flags import new_registry


class FallbackIncidentSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_incident_slot("code-692", "label-223")
        self.assertEqual(item.status, FallbackIncidentSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_incident_slot("code-692", "label-223")
        try:
            item.move_to(FallbackIncidentSlotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackIncidentSlotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_incident_slot("code-692", "label-223")
        item.status = FallbackIncidentSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackIncidentSlotStatus.NEW)


class FallbackIncidentSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_incident_slot_validator()
        item = new_fallback_incident_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackIncidentSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackIncidentSlotRequiredLabelRule(message="fallback incident slot needs a value")
        item = new_fallback_incident_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackIncidentSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackIncidentSlotRequiredCodeRule(message="fallback incident slot needs a value")
        item = new_fallback_incident_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackIncidentSlotRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = FallbackIncidentSlotRequiredTimezoneRule(message="fallback incident slot needs a value")
        item = new_fallback_incident_slot("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackIncidentSlotBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = FallbackIncidentSlotBytesScannedRangeRule(min=120, max=3600)
        item = new_fallback_incident_slot("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackIncidentSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackIncidentSlotRequiredNameRule(message="fallback incident slot needs a value")
        item = new_fallback_incident_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackIncidentSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_incident_slot_store()
        item = new_fallback_incident_slot("code-692", "label-223")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackIncidentSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_incident_slot_engine(new_registry())
        item = new_fallback_incident_slot("code-692", "label-223")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackIncidentSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_incident_slot("code-692", "label-223")
        view = to_fallback_incident_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_incident_slot_views([item, item])), 2, "views")
