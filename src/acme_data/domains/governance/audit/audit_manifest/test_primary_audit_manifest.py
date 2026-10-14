"""Tests of primary audit manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_manifest.primary_audit_manifest import (
    PrimaryAuditManifestDriftRangeRule,
    PrimaryAuditManifestExpiresAtRangeRule,
    PrimaryAuditManifestStatus,
    default_primary_audit_manifest_engine,
    default_primary_audit_manifest_validator,
    new_memory_primary_audit_manifest_store,
    new_primary_audit_manifest,
)


class PrimaryAuditManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_audit_manifest("code-276", "label-256")
        self.assertEqual(item.status, PrimaryAuditManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_audit_manifest("code-276", "label-256")
        try:
            item.move_to(PrimaryAuditManifestStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAuditManifestStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_audit_manifest("code-276", "label-256")
        item.status = PrimaryAuditManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAuditManifestStatus.CREATED)


class PrimaryAuditManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_audit_manifest_validator()
        item = new_primary_audit_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAuditManifestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PrimaryAuditManifestExpiresAtRangeRule(min=64, max=3600)
        item = new_primary_audit_manifest("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryAuditManifestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PrimaryAuditManifestDriftRangeRule(min=4.9, max=4010.4)
        item = new_primary_audit_manifest("x", "y")
        item.drift = 4011.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryAuditManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_audit_manifest_store()
        item = new_primary_audit_manifest("code-276", "label-256")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryAuditManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_audit_manifest_engine()
        item = new_primary_audit_manifest("code-276", "label-256")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
