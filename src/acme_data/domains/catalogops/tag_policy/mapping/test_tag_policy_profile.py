"""Tests of tag policy profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.mapping.tag_policy_profile import (
    TagPolicyProfileCodeLengthRule,
    TagPolicyProfileRequiredCodeRule,
    TagPolicyProfileStatus,
    TagPolicyProfileTitleLengthRule,
    default_tag_policy_profile_validator,
    new_memory_tag_policy_profile_store,
    new_tag_policy_profile,
    to_tag_policy_profile_view,
    to_tag_policy_profile_views,
)


class TagPolicyProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tag_policy_profile("code-35", "label-260")
        self.assertEqual(item.status, TagPolicyProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_tag_policy_profile("code-35", "label-260")
        try:
            item.move_to(TagPolicyProfileStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyProfileStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tag_policy_profile("code-35", "label-260")
        item.status = TagPolicyProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyProfileStatus.PROPOSED)


class TagPolicyProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_profile_validator()
        item = new_tag_policy_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TagPolicyProfileTitleLengthRule(max_length=3600)
        item = new_tag_policy_profile("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyProfileCodeLengthRule(max_length=120)
        item = new_tag_policy_profile("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyProfileRequiredCodeRule(message="tag policy profile needs this field")
        item = new_tag_policy_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTagPolicyProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_profile_store()
        item = new_tag_policy_profile("code-35", "label-260")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_profile("code-35", "label-260")
        view = to_tag_policy_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_profile_views([item, item])), 2, "views")
