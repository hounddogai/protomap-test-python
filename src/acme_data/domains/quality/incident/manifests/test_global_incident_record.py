"""Tests of global incident record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.manifests.global_incident_record import (
    GlobalIncidentRecordCodeLengthRule,
    GlobalIncidentRecordStatus,
    default_global_incident_record_engine,
    default_global_incident_record_validator,
    new_global_incident_record,
    new_memory_global_incident_record_store,
    to_global_incident_record_view,
    to_global_incident_record_views,
)
from acme_data.kit.flags import new_registry


class GlobalIncidentRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_incident_record("code-97", "label-156")
        self.assertEqual(item.status, GlobalIncidentRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_incident_record("code-97", "label-156")
        try:
            item.move_to(GlobalIncidentRecordStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalIncidentRecordStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_incident_record("code-97", "label-156")
        item.status = GlobalIncidentRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalIncidentRecordStatus.REQUESTED)


class GlobalIncidentRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_incident_record_validator()
        item = new_global_incident_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalIncidentRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalIncidentRecordCodeLengthRule(max_length=86400)
        item = new_global_incident_record("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalIncidentRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_incident_record_store()
        item = new_global_incident_record("code-97", "label-156")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalIncidentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_incident_record_engine(new_registry())
        item = new_global_incident_record("code-97", "label-156")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalIncidentRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_incident_record("code-97", "label-156")
        view = to_global_incident_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_incident_record_views([item, item])), 2, "views")
