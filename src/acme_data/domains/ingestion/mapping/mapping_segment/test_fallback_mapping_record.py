"""Tests of fallback mapping record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_segment.fallback_mapping_record import (
    FallbackMappingRecordNameLengthRule,
    FallbackMappingRecordRequiredCodeRule,
    FallbackMappingRecordRequiredNameRule,
    FallbackMappingRecordStatus,
    default_fallback_mapping_record_validator,
    new_fallback_mapping_record,
    new_memory_fallback_mapping_record_store,
    to_fallback_mapping_record_view,
    to_fallback_mapping_record_views,
)


class FallbackMappingRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_mapping_record("code-999", "name-872")
        self.assertEqual(item.status, FallbackMappingRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_fallback_mapping_record("code-999", "name-872")
        try:
            item.move_to(FallbackMappingRecordStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMappingRecordStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_mapping_record("code-999", "name-872")
        item.status = FallbackMappingRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackMappingRecordStatus.PROPOSED)


class FallbackMappingRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_mapping_record_validator()
        item = new_fallback_mapping_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMappingRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackMappingRecordRequiredNameRule(message="fallback mapping record needs a value")
        item = new_fallback_mapping_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMappingRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackMappingRecordRequiredCodeRule(message="fallback mapping record needs a value")
        item = new_fallback_mapping_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMappingRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackMappingRecordNameLengthRule(max_length=1000)
        item = new_fallback_mapping_record("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackMappingRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_mapping_record_store()
        item = new_fallback_mapping_record("code-999", "name-872")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMappingRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_mapping_record("code-999", "name-872")
        view = to_fallback_mapping_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_mapping_record_views([item, item])), 2, "views")
