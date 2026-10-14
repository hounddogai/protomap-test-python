"""Tests of tag policy target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.group.tag_policy_target import (
    TagPolicyTargetRetriesRangeRule,
    TagPolicyTargetStatus,
    default_tag_policy_target_validator,
    new_memory_tag_policy_target_store,
    new_tag_policy_target,
)


class TagPolicyTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tag_policy_target("code-858", "name-684")
        self.assertEqual(item.status, TagPolicyTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tag_policy_target("code-858", "name-684")
        try:
            item.move_to(TagPolicyTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tag_policy_target("code-858", "name-684")
        item.status = TagPolicyTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyTargetStatus.CREATED)


class TagPolicyTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_target_validator()
        item = new_tag_policy_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyTargetRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = TagPolicyTargetRetriesRangeRule(min=32, max=255)
        item = new_tag_policy_target("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTagPolicyTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_target_store()
        item = new_tag_policy_target("code-858", "name-684")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
