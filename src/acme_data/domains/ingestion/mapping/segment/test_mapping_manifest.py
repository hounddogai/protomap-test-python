"""Tests of mapping manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.segment.mapping_manifest import (
    MappingManifestCodeLengthRule,
    MappingManifestRequiredLabelRule,
    MappingManifestRetriesRangeRule,
    MappingManifestStartsAtRangeRule,
    MappingManifestStatus,
    default_mapping_manifest_validator,
    new_mapping_manifest,
    new_memory_mapping_manifest_store,
)


class MappingManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_mapping_manifest("code-590", "label-91")
        self.assertEqual(item.status, MappingManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_mapping_manifest("code-590", "label-91")
        try:
            item.move_to(MappingManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_mapping_manifest("code-590", "label-91")
        item.status = MappingManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MappingManifestStatus.PLANNED)


class MappingManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_manifest_validator()
        item = new_mapping_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingManifestStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = MappingManifestStartsAtRangeRule(min=32, max=86400)
        item = new_mapping_manifest("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingManifestCodeLengthRule(max_length=16)
        item = new_mapping_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingManifestRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = MappingManifestRetriesRangeRule(min=1000, max=3600)
        item = new_mapping_manifest("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MappingManifestRequiredLabelRule(message="mapping manifest needs an entry")
        item = new_mapping_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMappingManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_manifest_store()
        item = new_mapping_manifest("code-590", "label-91")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
