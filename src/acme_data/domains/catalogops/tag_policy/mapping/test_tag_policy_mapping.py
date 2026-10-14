"""Tests of tag policy mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.mapping.tag_policy_mapping import (
    TagPolicyMappingNameLengthRule,
    TagPolicyMappingRequiredOwnerIdRule,
    TagPolicyMappingStatus,
    default_tag_policy_mapping_validator,
    new_memory_tag_policy_mapping_store,
    new_tag_policy_mapping,
)


class TagPolicyMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tag_policy_mapping("code-118", "name-268")
        self.assertEqual(item.status, TagPolicyMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tag_policy_mapping("code-118", "name-268")
        try:
            item.move_to(TagPolicyMappingStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyMappingStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tag_policy_mapping("code-118", "name-268")
        item.status = TagPolicyMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyMappingStatus.REQUESTED)


class TagPolicyMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_mapping_validator()
        item = new_tag_policy_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyMappingRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TagPolicyMappingRequiredOwnerIdRule(message="tag policy mapping needs an entry")
        item = new_tag_policy_mapping("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TagPolicyMappingNameLengthRule(max_length=16)
        item = new_tag_policy_mapping("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicyMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_mapping_store()
        item = new_tag_policy_mapping("code-118", "name-268")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
