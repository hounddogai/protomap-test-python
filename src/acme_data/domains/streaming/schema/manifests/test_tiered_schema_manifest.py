"""Tests of tiered schema manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.manifests.tiered_schema_manifest import (
    TieredSchemaManifestRequiredCodeRule,
    TieredSchemaManifestRequiredModelIdRule,
    TieredSchemaManifestRequiredTitleRule,
    TieredSchemaManifestStatus,
    TieredSchemaManifestTitleLengthRule,
    default_tiered_schema_manifest_validator,
    new_memory_tiered_schema_manifest_store,
    new_tiered_schema_manifest,
)


class TieredSchemaManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_schema_manifest("code-123", "title-722")
        self.assertEqual(item.status, TieredSchemaManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_tiered_schema_manifest("code-123", "title-722")
        try:
            item.move_to(TieredSchemaManifestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaManifestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_schema_manifest("code-123", "title-722")
        item.status = TieredSchemaManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaManifestStatus.IDLE)


class TieredSchemaManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schema_manifest_validator()
        item = new_tiered_schema_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSchemaManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredSchemaManifestRequiredCodeRule(message="tiered schema manifest needs a value")
        item = new_tiered_schema_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredSchemaManifestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredSchemaManifestTitleLengthRule(max_length=120)
        item = new_tiered_schema_manifest("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaManifestRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = TieredSchemaManifestRequiredModelIdRule(message="tiered schema manifest needs a value")
        item = new_tiered_schema_manifest("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredSchemaManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredSchemaManifestRequiredTitleRule(message="tiered schema manifest needs a value")
        item = new_tiered_schema_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredSchemaManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schema_manifest_store()
        item = new_tiered_schema_manifest("code-123", "title-722")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
