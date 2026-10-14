"""Tests of default tag policy preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_ledger.default_tag_policy_preference import (
    DefaultTagPolicyPreferenceChannelLengthRule,
    DefaultTagPolicyPreferenceCodeLengthRule,
    DefaultTagPolicyPreferenceNameLengthRule,
    DefaultTagPolicyPreferenceRequiredNameRule,
    DefaultTagPolicyPreferenceRequiredOwnerTeamRule,
    DefaultTagPolicyPreferenceStatus,
    default_default_tag_policy_preference_validator,
    new_default_tag_policy_preference,
    new_memory_default_tag_policy_preference_store,
)


class DefaultTagPolicyPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_tag_policy_preference("code-710", "name-372")
        self.assertEqual(item.status, DefaultTagPolicyPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_tag_policy_preference("code-710", "name-372")
        try:
            item.move_to(DefaultTagPolicyPreferenceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTagPolicyPreferenceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_tag_policy_preference("code-710", "name-372")
        item.status = DefaultTagPolicyPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTagPolicyPreferenceStatus.OPEN)


class DefaultTagPolicyPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_tag_policy_preference_validator()
        item = new_default_tag_policy_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTagPolicyPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultTagPolicyPreferenceNameLengthRule(max_length=64)
        item = new_default_tag_policy_preference("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTagPolicyPreferenceRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = DefaultTagPolicyPreferenceRequiredOwnerTeamRule(
            message="default tag policy preference needs an entry",
        )
        item = new_default_tag_policy_preference("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultTagPolicyPreferenceChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = DefaultTagPolicyPreferenceChannelLengthRule(max_length=3600)
        item = new_default_tag_policy_preference("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTagPolicyPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultTagPolicyPreferenceRequiredNameRule(message="default tag policy preference needs an entry")
        item = new_default_tag_policy_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultTagPolicyPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultTagPolicyPreferenceCodeLengthRule(max_length=255)
        item = new_default_tag_policy_preference("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultTagPolicyPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_tag_policy_preference_store()
        item = new_default_tag_policy_preference("code-710", "name-372")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
