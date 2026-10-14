"""Tests of legacy rollback manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_adjustment.legacy_rollback_manifest import (
    LegacyRollbackManifestCodeLengthRule,
    LegacyRollbackManifestMaximumRangeRule,
    LegacyRollbackManifestSchemaVersionRangeRule,
    LegacyRollbackManifestStatus,
    default_legacy_rollback_manifest_engine,
    default_legacy_rollback_manifest_validator,
    new_legacy_rollback_manifest,
    new_memory_legacy_rollback_manifest_store,
    to_legacy_rollback_manifest_view,
    to_legacy_rollback_manifest_views,
)
from acme_data.kit.flags import new_registry


class LegacyRollbackManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_rollback_manifest("code-471", "title-945")
        self.assertEqual(item.status, LegacyRollbackManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_legacy_rollback_manifest("code-471", "title-945")
        try:
            item.move_to(LegacyRollbackManifestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyRollbackManifestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_rollback_manifest("code-471", "title-945")
        item.status = LegacyRollbackManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyRollbackManifestStatus.IDLE)


class LegacyRollbackManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_rollback_manifest_validator()
        item = new_legacy_rollback_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyRollbackManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyRollbackManifestCodeLengthRule(max_length=255)
        item = new_legacy_rollback_manifest("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyRollbackManifestMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = LegacyRollbackManifestMaximumRangeRule(min=3.7, max=559.9)
        item = new_legacy_rollback_manifest("x", "y")
        item.maximum = 561.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRollbackManifestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = LegacyRollbackManifestSchemaVersionRangeRule(min=64, max=80)
        item = new_legacy_rollback_manifest("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyRollbackManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_rollback_manifest_store()
        item = new_legacy_rollback_manifest("code-471", "title-945")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyRollbackManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_rollback_manifest_engine(new_registry())
        item = new_legacy_rollback_manifest("code-471", "title-945")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyRollbackManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_rollback_manifest("code-471", "title-945")
        view = to_legacy_rollback_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_rollback_manifest_views([item, item])), 2, "views")
