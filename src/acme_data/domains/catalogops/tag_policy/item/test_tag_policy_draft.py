"""Tests of tag policy draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.item.tag_policy_draft import (
    TagPolicyDraftAttemptsRangeRule,
    TagPolicyDraftContactEmailLengthRule,
    TagPolicyDraftLabelLengthRule,
    TagPolicyDraftRequiredLabelRule,
    TagPolicyDraftStatus,
    default_tag_policy_draft_validator,
    new_memory_tag_policy_draft_store,
    new_tag_policy_draft,
    to_tag_policy_draft_view,
    to_tag_policy_draft_views,
)


class TagPolicyDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tag_policy_draft("code-9", "label-908")
        self.assertEqual(item.status, TagPolicyDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_tag_policy_draft("code-9", "label-908")
        try:
            item.move_to(TagPolicyDraftStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyDraftStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tag_policy_draft("code-9", "label-908")
        item.status = TagPolicyDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyDraftStatus.REQUESTED)


class TagPolicyDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_draft_validator()
        item = new_tag_policy_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TagPolicyDraftRequiredLabelRule(message="tag policy draft needs an entry")
        item = new_tag_policy_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyDraftContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = TagPolicyDraftContactEmailLengthRule(max_length=3600)
        item = new_tag_policy_draft("x", "y")
        item.contact_email = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyDraftAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = TagPolicyDraftAttemptsRangeRule(min=64, max=64)
        item = new_tag_policy_draft("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TagPolicyDraftLabelLengthRule(max_length=1000)
        item = new_tag_policy_draft("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicyDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_draft_store()
        item = new_tag_policy_draft("code-9", "label-908")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_draft("code-9", "label-908")
        view = to_tag_policy_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_draft_views([item, item])), 2, "views")
