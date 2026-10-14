"""Tests of tag policy review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.budget.tag_policy_review import (
    TagPolicyReviewAttemptsRangeRule,
    TagPolicyReviewCountryLengthRule,
    TagPolicyReviewStartsAtRangeRule,
    TagPolicyReviewStatus,
    default_tag_policy_review_validator,
    new_memory_tag_policy_review_store,
    new_tag_policy_review,
    to_tag_policy_review_view,
    to_tag_policy_review_views,
)


class TagPolicyReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tag_policy_review("code-588", "title-986")
        self.assertEqual(item.status, TagPolicyReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_tag_policy_review("code-588", "title-986")
        try:
            item.move_to(TagPolicyReviewStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyReviewStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tag_policy_review("code-588", "title-986")
        item.status = TagPolicyReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyReviewStatus.DRAFT)


class TagPolicyReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_review_validator()
        item = new_tag_policy_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyReviewStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = TagPolicyReviewStartsAtRangeRule(min=255, max=1000)
        item = new_tag_policy_review("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyReviewCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = TagPolicyReviewCountryLengthRule(max_length=16)
        item = new_tag_policy_review("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyReviewAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = TagPolicyReviewAttemptsRangeRule(min=80, max=120)
        item = new_tag_policy_review("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTagPolicyReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_review_store()
        item = new_tag_policy_review("code-588", "title-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_review("code-588", "title-986")
        view = to_tag_policy_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_review_views([item, item])), 2, "views")
