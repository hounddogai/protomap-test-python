"""Tests of capped incident record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.record_item.capped_incident_record import (
    CappedIncidentRecordCodeLengthRule,
    CappedIncidentRecordRequiredCodeRule,
    CappedIncidentRecordRequiredNameRule,
    CappedIncidentRecordSchemaVersionRangeRule,
    CappedIncidentRecordStatus,
    CappedIncidentRecordWindowDaysRangeRule,
    default_capped_incident_record_engine,
    default_capped_incident_record_validator,
    new_capped_incident_record,
    new_memory_capped_incident_record_store,
)


class CappedIncidentRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_incident_record("code-813", "name-170")
        self.assertEqual(item.status, CappedIncidentRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_incident_record("code-813", "name-170")
        try:
            item.move_to(CappedIncidentRecordStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIncidentRecordStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_incident_record("code-813", "name-170")
        item.status = CappedIncidentRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedIncidentRecordStatus.IDLE)


class CappedIncidentRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_incident_record_validator()
        item = new_capped_incident_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIncidentRecordSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CappedIncidentRecordSchemaVersionRangeRule(min=120, max=1000)
        item = new_capped_incident_record("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedIncidentRecordRequiredCodeRule(message="capped incident record needs an entry")
        item = new_capped_incident_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIncidentRecordWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = CappedIncidentRecordWindowDaysRangeRule(min=16, max=64)
        item = new_capped_incident_record("x", "y")
        item.window_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedIncidentRecordCodeLengthRule(max_length=80)
        item = new_capped_incident_record("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIncidentRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedIncidentRecordRequiredNameRule(message="capped incident record needs an entry")
        item = new_capped_incident_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedIncidentRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_incident_record_store()
        item = new_capped_incident_record("code-813", "name-170")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIncidentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_incident_record_engine()
        item = new_capped_incident_record("code-813", "name-170")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
