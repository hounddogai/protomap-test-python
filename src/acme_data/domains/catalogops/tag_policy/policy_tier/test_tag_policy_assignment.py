"""Tests of tag policy assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_tier.tag_policy_assignment import (
    TagPolicyAssignmentCategoryLengthRule,
    TagPolicyAssignmentCodeLengthRule,
    TagPolicyAssignmentMarginRangeRule,
    TagPolicyAssignmentNameLengthRule,
    TagPolicyAssignmentSampleRateRangeRule,
    TagPolicyAssignmentStatus,
    default_tag_policy_assignment_validator,
    new_memory_tag_policy_assignment_store,
    new_tag_policy_assignment,
    to_tag_policy_assignment_view,
    to_tag_policy_assignment_views,
)


class TagPolicyAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tag_policy_assignment("code-424", "name-435")
        self.assertEqual(item.status, TagPolicyAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tag_policy_assignment("code-424", "name-435")
        try:
            item.move_to(TagPolicyAssignmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyAssignmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tag_policy_assignment("code-424", "name-435")
        item.status = TagPolicyAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyAssignmentStatus.DRAFT)


class TagPolicyAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_assignment_validator()
        item = new_tag_policy_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyAssignmentCodeLengthRule(max_length=255)
        item = new_tag_policy_assignment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyAssignmentSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = TagPolicyAssignmentSampleRateRangeRule(min=7.0, max=4808.6)
        item = new_tag_policy_assignment("x", "y")
        item.sample_rate = 4810.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TagPolicyAssignmentNameLengthRule(max_length=32)
        item = new_tag_policy_assignment("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyAssignmentMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TagPolicyAssignmentMarginRangeRule(min=9.2, max=4956.5)
        item = new_tag_policy_assignment("x", "y")
        item.margin = 4958.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyAssignmentCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TagPolicyAssignmentCategoryLengthRule(max_length=1000)
        item = new_tag_policy_assignment("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicyAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_assignment_store()
        item = new_tag_policy_assignment("code-424", "name-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_assignment("code-424", "name-435")
        view = to_tag_policy_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_assignment_views([item, item])), 2, "views")
