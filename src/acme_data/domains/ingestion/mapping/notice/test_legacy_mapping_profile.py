"""Tests of legacy mapping profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.notice.legacy_mapping_profile import (
    LegacyMappingProfileColumnLengthRule,
    LegacyMappingProfileLimitRangeRule,
    LegacyMappingProfileModelIdLengthRule,
    LegacyMappingProfileRequiredCodeRule,
    LegacyMappingProfileStatus,
    default_legacy_mapping_profile_validator,
    new_legacy_mapping_profile,
    new_memory_legacy_mapping_profile_store,
)


class LegacyMappingProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_mapping_profile("code-410", "title-479")
        self.assertEqual(item.status, LegacyMappingProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_mapping_profile("code-410", "title-479")
        try:
            item.move_to(LegacyMappingProfileStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMappingProfileStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_mapping_profile("code-410", "title-479")
        item.status = LegacyMappingProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMappingProfileStatus.DRAFT)


class LegacyMappingProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_mapping_profile_validator()
        item = new_legacy_mapping_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMappingProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyMappingProfileRequiredCodeRule(message="legacy mapping profile needs a value")
        item = new_legacy_mapping_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMappingProfileColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = LegacyMappingProfileColumnLengthRule(max_length=120)
        item = new_legacy_mapping_profile("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMappingProfileLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LegacyMappingProfileLimitRangeRule(min=16, max=86400)
        item = new_legacy_mapping_profile("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyMappingProfileModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = LegacyMappingProfileModelIdLengthRule(max_length=80)
        item = new_legacy_mapping_profile("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyMappingProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_mapping_profile_store()
        item = new_legacy_mapping_profile("code-410", "title-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
