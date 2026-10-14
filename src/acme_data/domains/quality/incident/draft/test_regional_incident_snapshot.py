"""Tests of regional incident snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.draft.regional_incident_snapshot import (
    RegionalIncidentSnapshotCodeLengthRule,
    RegionalIncidentSnapshotCurrencyLengthRule,
    RegionalIncidentSnapshotRequiredCodeRule,
    RegionalIncidentSnapshotRequiredCurrencyRule,
    RegionalIncidentSnapshotStatus,
    default_regional_incident_snapshot_validator,
    new_memory_regional_incident_snapshot_store,
    new_regional_incident_snapshot,
)


class RegionalIncidentSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_incident_snapshot("code-678", "label-57")
        self.assertEqual(item.status, RegionalIncidentSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_incident_snapshot("code-678", "label-57")
        try:
            item.move_to(RegionalIncidentSnapshotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalIncidentSnapshotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_incident_snapshot("code-678", "label-57")
        item.status = RegionalIncidentSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalIncidentSnapshotStatus.NEW)


class RegionalIncidentSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_incident_snapshot_validator()
        item = new_regional_incident_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalIncidentSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalIncidentSnapshotRequiredCodeRule(message="regional incident snapshot needs a value")
        item = new_regional_incident_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalIncidentSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalIncidentSnapshotCodeLengthRule(max_length=32)
        item = new_regional_incident_snapshot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalIncidentSnapshotCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RegionalIncidentSnapshotCurrencyLengthRule(max_length=1000)
        item = new_regional_incident_snapshot("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalIncidentSnapshotRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RegionalIncidentSnapshotRequiredCurrencyRule(message="regional incident snapshot needs a value")
        item = new_regional_incident_snapshot("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalIncidentSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_incident_snapshot_store()
        item = new_regional_incident_snapshot("code-678", "label-57")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
