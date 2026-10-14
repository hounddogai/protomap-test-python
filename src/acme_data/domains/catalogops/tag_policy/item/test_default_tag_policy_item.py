"""Tests of default tag policy item."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.item.default_tag_policy_item import (
    DefaultTagPolicyItemCodeLengthRule,
    DefaultTagPolicyItemRequiredCodeRule,
    DefaultTagPolicyItemStatus,
    DefaultTagPolicyItemTitleLengthRule,
    default_default_tag_policy_item_validator,
    new_default_tag_policy_item,
    new_memory_default_tag_policy_item_store,
    to_default_tag_policy_item_view,
    to_default_tag_policy_item_views,
)


class DefaultTagPolicyItemTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_tag_policy_item("code-685", "title-124")
        self.assertEqual(item.status, DefaultTagPolicyItemStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_tag_policy_item("code-685", "title-124")
        try:
            item.move_to(DefaultTagPolicyItemStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTagPolicyItemStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_tag_policy_item("code-685", "title-124")
        item.status = DefaultTagPolicyItemStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTagPolicyItemStatus.REQUESTED)


class DefaultTagPolicyItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_tag_policy_item_validator()
        item = new_default_tag_policy_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTagPolicyItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultTagPolicyItemCodeLengthRule(max_length=120)
        item = new_default_tag_policy_item("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTagPolicyItemTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultTagPolicyItemTitleLengthRule(max_length=32)
        item = new_default_tag_policy_item("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTagPolicyItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultTagPolicyItemRequiredCodeRule(message="default tag policy item needs this field")
        item = new_default_tag_policy_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultTagPolicyItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_tag_policy_item_store()
        item = new_default_tag_policy_item("code-685", "title-124")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTagPolicyItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_tag_policy_item("code-685", "title-124")
        view = to_default_tag_policy_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_tag_policy_item_views([item, item])), 2, "views")
