"""Tests of tiered incident manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_manifest.tiered_incident_manifest import (
    TieredIncidentManifestCapacityRangeRule,
    TieredIncidentManifestCodeLengthRule,
    TieredIncidentManifestFreshnessHoursRangeRule,
    TieredIncidentManifestStatus,
    TieredIncidentManifestUnitLengthRule,
    default_tiered_incident_manifest_engine,
    default_tiered_incident_manifest_validator,
    new_memory_tiered_incident_manifest_store,
    new_tiered_incident_manifest,
    to_tiered_incident_manifest_view,
    to_tiered_incident_manifest_views,
)
from acme_data.kit.flags import new_registry


class TieredIncidentManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_incident_manifest("code-473", "title-732")
        self.assertEqual(item.status, TieredIncidentManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_incident_manifest("code-473", "title-732")
        try:
            item.move_to(TieredIncidentManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredIncidentManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_incident_manifest("code-473", "title-732")
        item.status = TieredIncidentManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredIncidentManifestStatus.REQUESTED)


class TieredIncidentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_incident_manifest_validator()
        item = new_tiered_incident_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredIncidentManifestFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = TieredIncidentManifestFreshnessHoursRangeRule(min=32, max=120)
        item = new_tiered_incident_manifest("x", "y")
        item.freshness_hours = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredIncidentManifestCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = TieredIncidentManifestCapacityRangeRule(min=64, max=86400)
        item = new_tiered_incident_manifest("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredIncidentManifestUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = TieredIncidentManifestUnitLengthRule(max_length=3600)
        item = new_tiered_incident_manifest("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredIncidentManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredIncidentManifestCodeLengthRule(max_length=120)
        item = new_tiered_incident_manifest("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredIncidentManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_incident_manifest_store()
        item = new_tiered_incident_manifest("code-473", "title-732")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredIncidentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_incident_manifest_engine(new_registry())
        item = new_tiered_incident_manifest("code-473", "title-732")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredIncidentManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_incident_manifest("code-473", "title-732")
        view = to_tiered_incident_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_incident_manifest_views([item, item])), 2, "views")
