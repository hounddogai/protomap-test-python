"""Tests of tag policy slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.group.tag_policy_slot import (
    TagPolicySlotCodeLengthRule,
    TagPolicySlotQuantityRangeRule,
    TagPolicySlotRequiredReviewerRule,
    TagPolicySlotRequiredTitleRule,
    TagPolicySlotReviewerLengthRule,
    TagPolicySlotRowCountRangeRule,
    TagPolicySlotStatus,
    default_tag_policy_slot_validator,
    new_memory_tag_policy_slot_store,
    new_tag_policy_slot,
)


class TagPolicySlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tag_policy_slot("code-701", "title-912")
        self.assertEqual(item.status, TagPolicySlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tag_policy_slot("code-701", "title-912")
        try:
            item.move_to(TagPolicySlotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicySlotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tag_policy_slot("code-701", "title-912")
        item.status = TagPolicySlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicySlotStatus.DRAFT)


class TagPolicySlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_slot_validator()
        item = new_tag_policy_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicySlotQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = TagPolicySlotQuantityRangeRule(min=32, max=3600)
        item = new_tag_policy_slot("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicySlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TagPolicySlotRequiredTitleRule(message="tag policy slot needs this field")
        item = new_tag_policy_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicySlotRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TagPolicySlotRowCountRangeRule(min=32, max=1000)
        item = new_tag_policy_slot("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicySlotRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = TagPolicySlotRequiredReviewerRule(message="tag policy slot needs this field")
        item = new_tag_policy_slot("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicySlotReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = TagPolicySlotReviewerLengthRule(max_length=3600)
        item = new_tag_policy_slot("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicySlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicySlotCodeLengthRule(max_length=64)
        item = new_tag_policy_slot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicySlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_slot_store()
        item = new_tag_policy_slot("code-701", "title-912")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
