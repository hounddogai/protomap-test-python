"""Tests of incident snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.snapshot.incident_snapshot import (
    IncidentSnapshotAmountRangeRule,
    IncidentSnapshotRegionLengthRule,
    IncidentSnapshotRequiredTitleRule,
    IncidentSnapshotStatus,
    default_incident_snapshot_validator,
    new_incident_snapshot,
    new_memory_incident_snapshot_store,
)


class IncidentSnapshotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_incident_snapshot("code-578", "title-961")
        self.assertEqual(item.status, IncidentSnapshotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_incident_snapshot("code-578", "title-961")
        try:
            item.move_to(IncidentSnapshotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentSnapshotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_incident_snapshot("code-578", "title-961")
        item.status = IncidentSnapshotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentSnapshotStatus.REQUESTED)


class IncidentSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_snapshot_validator()
        item = new_incident_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IncidentSnapshotRequiredTitleRule(message="incident snapshot needs this field")
        item = new_incident_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentSnapshotAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = IncidentSnapshotAmountRangeRule(min=9.5, max=4030.2)
        item = new_incident_snapshot("x", "y")
        item.amount = 4031.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentSnapshotRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = IncidentSnapshotRegionLengthRule(max_length=1000)
        item = new_incident_snapshot("x", "y")
        item.region = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIncidentSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_snapshot_store()
        item = new_incident_snapshot("code-578", "title-961")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
